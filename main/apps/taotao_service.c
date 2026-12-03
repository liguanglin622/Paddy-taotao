/*
 * 桃桃 · 情感交互固件
 * 语音唤醒「你好，桃桃」→ 连续对话 → 说「结束」退出
 *
 * 设备每 5 秒录一段（BSP 固定长度），先做本地能量门限，静音段不上传；
 * 有声音才送到后端 /api/v1/wake/check 做 ASR + 唤醒词/结束词判断。
 * 唤醒后同一段识别文字直接走 /api/v1/text，不再重复上传音频。
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "taotao_service.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "esp_crt_bundle.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"
#include "sdgoods_app_sdk.h"
#include "sdgoods_audio.h"
#include "sdgoods_wifi.h"

#define TAG "taotao_svc"
#define MAX_JSON_BYTES     (16 * 1024)
#define MAX_AUDIO_BYTES    (2 * 1024 * 1024)
#define FEELING_HOLD_MS    700
#define SPEECH_RMS         500
#define SPEECH_PEAK        6000
#define HTTP_TIMEOUT_MS    120000

extern const uint8_t wake_ack_wav_start[] asm("_binary_wake_ack_wav_start");
extern const uint8_t wake_ack_wav_end[]   asm("_binary_wake_ack_wav_end");
extern const uint8_t goodbye_wav_start[]  asm("_binary_goodbye_wav_start");
extern const uint8_t goodbye_wav_end[]    asm("_binary_goodbye_wav_end");

static TaskHandle_t s_task;
static volatile taotao_phase_t s_phase = TAOTAO_PHASE_WAKE;
static volatile taotao_emotion_t s_emotion = TAOTAO_EMO_LISTENING;
static volatile taotao_error_t s_error = TAOTAO_ERR_NONE;
static volatile float s_mouth;
static volatile uint8_t s_affection = 50;
static volatile bool s_wifi_ok;
static bool s_started;

static volatile bool s_paused = true;
static volatile bool s_conversation;
static volatile bool s_force_wake;

/* 安抚段结束、切换到回答表情 */
static volatile bool s_has_switch;
static volatile uint32_t s_switch_at_ms;
static volatile uint32_t s_speak_start_ms;
static volatile taotao_emotion_t s_switch_emotion = TAOTAO_EMO_NEUTRAL;

typedef struct {
    char user_emotion[24];
    char assistant_emotion[24];
    char audio_url[512];
    char reply[512];
    char comfort[256];
    char asr_text[512];
    int comfort_ms;
} chat_result_t;

typedef struct {
    char text[512];
    bool wake;
    bool end;
} wake_result_t;

static void set_phase(taotao_phase_t phase)
{
    s_phase = phase;
}

static void set_error(taotao_error_t err, taotao_emotion_t emo)
{
    s_error = err;
    s_emotion = emo;
    s_mouth = 0.0f;
    s_phase = TAOTAO_PHASE_ERROR;
}

static taotao_emotion_t parse_emotion(const char *s)
{
    if (!s || !s[0]) return TAOTAO_EMO_NEUTRAL;
    if (strcmp(s, "happy") == 0) return TAOTAO_EMO_HAPPY;
    if (strcmp(s, "shy") == 0) return TAOTAO_EMO_SHY;
    if (strcmp(s, "angry") == 0) return TAOTAO_EMO_ANGRY;
    if (strcmp(s, "sad") == 0) return TAOTAO_EMO_SAD;
    if (strcmp(s, "surprised") == 0) return TAOTAO_EMO_SURPRISED;
    if (strcmp(s, "excited") == 0) return TAOTAO_EMO_EXCITED;
    if (strcmp(s, "playful") == 0) return TAOTAO_EMO_PLAYFUL;
    if (strcmp(s, "thinking") == 0) return TAOTAO_EMO_THINKING;
    if (strcmp(s, "listening") == 0) return TAOTAO_EMO_LISTENING;
    return TAOTAO_EMO_NEUTRAL;
}

static void audio_level_cb(float level, void *ctx)
{
    (void)ctx;
    s_mouth = level;
    if (s_has_switch) {
        const uint32_t elapsed = (xTaskGetTickCount() - s_speak_start_ms) * portTICK_PERIOD_MS;
        if (elapsed >= s_switch_at_ms) {
            s_emotion = s_switch_emotion;
            s_has_switch = false;
        }
    }
}

static void put_le16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)(v & 0xff);
    p[1] = (uint8_t)(v >> 8);
}

static void put_le32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xff);
    p[1] = (uint8_t)((v >> 8) & 0xff);
    p[2] = (uint8_t)((v >> 16) & 0xff);
    p[3] = (uint8_t)(v >> 24);
}

static uint8_t *make_wav(const int16_t *pcm, size_t samples, size_t *out_len)
{
    const size_t bytes = samples * sizeof(int16_t);
    uint8_t *wav = heap_caps_malloc(44 + bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!wav) return NULL;
    memcpy(wav, "RIFF", 4);
    put_le32(wav + 4, (uint32_t)(36 + bytes));
    memcpy(wav + 8, "WAVEfmt ", 8);
    put_le32(wav + 16, 16);
    put_le16(wav + 20, 1);
    put_le16(wav + 22, 1);
    put_le32(wav + 24, 16000);
    put_le32(wav + 28, 16000 * 2);
    put_le16(wav + 32, 2);
    put_le16(wav + 34, 16);
    memcpy(wav + 36, "data", 4);
    put_le32(wav + 40, (uint32_t)bytes);
    memcpy(wav + 44, pcm, bytes);
    *out_len = 44 + bytes;
    return wav;
}

static bool backend_url(char *out, size_t out_len, const char *path)
{
    const char *base = CONFIG_TAOTAOAI_BACKEND_URL;
    if (!base || !base[0]) return false;
    int n = snprintf(out, out_len, "%s%s", base, path);
    return n > 0 && (size_t)n < out_len;
}

static void device_id(char *out, size_t cap)
{
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    snprintf(out, cap, "SDG02-%02X%02X%02X", mac[3], mac[4], mac[5]);
}

/* 手动 open/write/fetch/read：esp_http_client_perform() 会把响应体读空丢弃。 */
static bool http_request(const char *path, const char *content_type,
                         const void *body, size_t body_len,
                         char *resp, size_t resp_cap)
{
    char url[320];
    if (!backend_url(url, sizeof(url), path)) {
        ESP_LOGE(TAG, "backend URL is empty");
        return false;
    }
    esp_http_client_config_t cfg = {
        .url = url,
        .method = HTTP_METHOD_POST,
        .timeout_ms = HTTP_TIMEOUT_MS,
        .crt_bundle_attach = esp_crt_bundle_attach,
        .buffer_size = 2048,
    };
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (!client) return false;

    char dev[32];
    device_id(dev, sizeof(dev));
    char auth[96];
    snprintf(auth, sizeof(auth), "Bearer %s", CONFIG_TAOTAOAI_DEVICE_TOKEN);
    esp_http_client_set_header(client, "Content-Type", content_type);
    esp_http_client_set_header(client, "X-Device-Id", dev);
    esp_http_client_set_header(client, "Authorization", auth);

    esp_err_t err = esp_http_client_open(client, (int)body_len);
    int status = 0;
    int n = 0;
    if (err == ESP_OK && body_len > 0) {
        const uint8_t *p = (const uint8_t *)body;
        size_t sent = 0;
        while (sent < body_len) {
            int w = esp_http_client_write(client, (const char *)p + sent, (int)(body_len - sent));
            if (w <= 0) {
                err = ESP_FAIL;
                break;
            }
            sent += (size_t)w;
        }
    }
    if (err == ESP_OK) {
        esp_http_client_fetch_headers(client);
        status = esp_http_client_get_status_code(client);
        if (status == 200) {
            while (n < (int)resp_cap - 1) {
                int r = esp_http_client_read(client, resp + n, (int)resp_cap - 1 - n);
                if (r <= 0) break;
                n += r;
            }
        }
    }
    esp_http_client_close(client);
    esp_http_client_cleanup(client);

    if (err != ESP_OK || status != 200 || n <= 0) {
        ESP_LOGE(TAG, "HTTP %s failed: err=%s status=%d bytes=%d",
                 path, esp_err_to_name(err), status, n);
        return false;
    }
    resp[n] = '\0';
    return true;
}

static bool parse_chat_json(const char *json, chat_result_t *out)
{
    cJSON *root = cJSON_Parse(json);
    if (!root) return false;
    const cJSON *item;
    item = cJSON_GetObjectItemCaseSensitive(root, "reply");
    if (cJSON_IsString(item)) snprintf(out->reply, sizeof(out->reply), "%s", item->valuestring);
    item = cJSON_GetObjectItemCaseSensitive(root, "comfort");
    if (cJSON_IsString(item)) snprintf(out->comfort, sizeof(out->comfort), "%s", item->valuestring);
    item = cJSON_GetObjectItemCaseSensitive(root, "asr_text");
    if (cJSON_IsString(item)) snprintf(out->asr_text, sizeof(out->asr_text), "%s", item->valuestring);
    item = cJSON_GetObjectItemCaseSensitive(root, "user_emotion");
    if (cJSON_IsString(item)) snprintf(out->user_emotion, sizeof(out->user_emotion), "%s", item->valuestring);
    item = cJSON_GetObjectItemCaseSensitive(root, "assistant_emotion");
    if (cJSON_IsString(item)) snprintf(out->assistant_emotion, sizeof(out->assistant_emotion), "%s", item->valuestring);
    item = cJSON_GetObjectItemCaseSensitive(root, "audio_url");
    if (cJSON_IsString(item)) snprintf(out->audio_url, sizeof(out->audio_url), "%s", item->valuestring);
    item = cJSON_GetObjectItemCaseSensitive(root, "comfort_ms");
    if (cJSON_IsNumber(item)) out->comfort_ms = item->valueint;
    item = cJSON_GetObjectItemCaseSensitive(root, "affection");
    if (cJSON_IsNumber(item)) {
        int v = item->valueint;
        if (v < 0) v = 0;
        if (v > 100) v = 100;
        s_affection = (uint8_t)v;
    }
    cJSON_Delete(root);
    return out->audio_url[0] != '\0';
}

static bool post_text(const char *text, chat_result_t *out)
{
    cJSON *root = cJSON_CreateObject();
    if (!root) return false;
    char dev[32];
    device_id(dev, sizeof(dev));
    cJSON_AddStringToObject(root, "text", text);
    cJSON_AddStringToObject(root, "device_id", dev);
    char *body = cJSON_PrintUnformatted(root);
    cJSON_Delete(root);
    if (!body) return false;

    char *resp = heap_caps_malloc(MAX_JSON_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    bool ok = false;
    if (resp) {
        ok = http_request("/api/v1/text", "application/json", body, strlen(body), resp, MAX_JSON_BYTES);
        if (ok) ok = parse_chat_json(resp, out);
        heap_caps_free(resp);
    }
    cJSON_free(body);
    return ok;
}

static bool post_wake(const uint8_t *wav, size_t wav_len, wake_result_t *out)
{
    char *resp = heap_caps_malloc(MAX_JSON_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!resp) return false;
    bool ok = http_request("/api/v1/wake/check", "audio/wav", wav, wav_len, resp, MAX_JSON_BYTES);
    if (ok) {
        cJSON *root = cJSON_Parse(resp);
        if (root) {
            const cJSON *item = cJSON_GetObjectItemCaseSensitive(root, "text");
            if (cJSON_IsString(item)) snprintf(out->text, sizeof(out->text), "%s", item->valuestring);
            item = cJSON_GetObjectItemCaseSensitive(root, "wake");
            out->wake = cJSON_IsTrue(item);
            item = cJSON_GetObjectItemCaseSensitive(root, "end");
            out->end = cJSON_IsTrue(item);
            cJSON_Delete(root);
        } else {
            ok = false;
        }
    }
    heap_caps_free(resp);
    return ok;
}

static esp_err_t download_audio(const char *audio_url, uint8_t **out, size_t *out_len)
{
    char url[768];
    if (strncmp(audio_url, "http://", 7) == 0 || strncmp(audio_url, "https://", 8) == 0) {
        snprintf(url, sizeof(url), "%s", audio_url);
    } else if (!backend_url(url, sizeof(url), audio_url)) {
        return ESP_ERR_INVALID_ARG;
    }
    esp_http_client_config_t cfg = {
        .url = url,
        .method = HTTP_METHOD_GET,
        .timeout_ms = 60000,
        .crt_bundle_attach = esp_crt_bundle_attach,
        .buffer_size = 2048,
    };
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (!client) return ESP_ERR_NO_MEM;
    if (esp_http_client_open(client, 0) != ESP_OK) {
        esp_http_client_cleanup(client);
        return ESP_FAIL;
    }
    const int64_t announced = esp_http_client_fetch_headers(client);
    if (esp_http_client_get_status_code(client) != 200 || announced <= 0 ||
        announced > MAX_AUDIO_BYTES) {
        esp_http_client_close(client);
        esp_http_client_cleanup(client);
        return ESP_ERR_INVALID_SIZE;
    }
    uint8_t *buf = heap_caps_malloc((size_t)announced, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!buf) {
        esp_http_client_close(client);
        esp_http_client_cleanup(client);
        return ESP_ERR_NO_MEM;
    }
    size_t off = 0;
    while (off < (size_t)announced) {
        int r = esp_http_client_read(client, (char *)buf + off, (int)((size_t)announced - off));
        if (r <= 0) break;
        off += (size_t)r;
    }
    esp_http_client_close(client);
    esp_http_client_cleanup(client);
    if (off != (size_t)announced) {
        heap_caps_free(buf);
        return ESP_FAIL;
    }
    *out = buf;
    *out_len = off;
    return ESP_OK;
}

static bool connect_wifi(void)
{
    if (sdgoods_wifi_is_connected()) {
        s_wifi_ok = true;
        return true;
    }
    char ssid[SDGOODS_WIFI_NAME_MAX + 1] = {0};
    char pass[SDGOODS_WIFI_PASS_MAX + 1] = {0};
    bool have = sdgoods_wifi_cred_cb(ssid, pass);
    if (!have) {
        snprintf(ssid, sizeof(ssid), "%s", CONFIG_TAOTAOAI_WIFI_SSID);
        snprintf(pass, sizeof(pass), "%s", CONFIG_TAOTAOAI_WIFI_PASSWORD);
        have = ssid[0] != '\0';
    }
    if (!have) {
        s_wifi_ok = false;
        return false;
    }
    esp_err_t err = sdgoods_wifi_connect(ssid, pass);
    s_wifi_ok = (err == ESP_OK);
    return s_wifi_ok;
}

static bool pcm_has_speech(const int16_t *pcm, size_t samples)
{
    if (!pcm || samples < 1600) return false;
    int64_t sum = 0;
    int peak = 0;
    size_t count = 0;
    for (size_t i = 0; i < samples; i += 8) {
        int32_t v = pcm[i];
        sum += (int64_t)v * v;
        int a = v < 0 ? -v : v;
        if (a > peak) peak = a;
        count++;
    }
    int rms = (int)sqrtf((float)((double)sum / (double)count));
    ESP_LOGI(TAG, "chunk rms=%d peak=%d", rms, peak);
    return rms >= SPEECH_RMS || peak >= SPEECH_PEAK;
}

static bool record_chunk(uint8_t **wav, size_t *wav_len,
                         const int16_t **pcm_out, size_t *samples_out)
{
    esp_err_t err = sdgoods_audio_record();
    if (err != ESP_OK) return false;
    const int16_t *pcm = sdgoods_audio_record_data(samples_out);
    if (!pcm || *samples_out == 0) return false;
    *pcm_out = pcm;
    *wav = make_wav(pcm, *samples_out, wav_len);
    return *wav != NULL;
}

static void play_asset(const uint8_t *start, const uint8_t *end)
{
    sdgoods_audio_play_wav(start, (size_t)(end - start), NULL, NULL);
}

static bool play_reply(chat_result_t *r)
{
    const taotao_emotion_t user_emo = parse_emotion(r->user_emotion);
    const taotao_emotion_t assist_emo = parse_emotion(r->assistant_emotion);

    s_emotion = user_emo;
    s_phase = TAOTAO_PHASE_FEELING;
    vTaskDelay(pdMS_TO_TICKS(FEELING_HOLD_MS));

    uint8_t *audio = NULL;
    size_t audio_len = 0;
    if (download_audio(r->audio_url, &audio, &audio_len) != ESP_OK) {
        set_error(TAOTAO_ERR_HTTP, TAOTAO_EMO_SAD);
        return false;
    }

    s_emotion = r->comfort_ms > 250 ? user_emo : assist_emo;
    s_switch_emotion = assist_emo;
    s_has_switch = r->comfort_ms > 250;
    s_switch_at_ms = (uint32_t)r->comfort_ms;
    s_speak_start_ms = xTaskGetTickCount();
    s_phase = TAOTAO_PHASE_SPEAKING;

    esp_err_t err = sdgoods_audio_play_wav(audio, audio_len, audio_level_cb, NULL);
    heap_caps_free(audio);
    s_mouth = 0.0f;
    s_has_switch = false;
    if (err != ESP_OK) {
        set_error(TAOTAO_ERR_AUDIO, TAOTAO_EMO_SAD);
        return false;
    }
    return true;
}

static void taotao_task(void *arg)
{
    (void)arg;
    for (;;) {
        if (s_paused) {
            vTaskDelay(pdMS_TO_TICKS(200));
            continue;
        }
        if (!connect_wifi()) {
            set_error(TAOTAO_ERR_WIFI, TAOTAO_EMO_SAD);
            vTaskDelay(pdMS_TO_TICKS(3000));
            continue;
        }

        if (!s_conversation) {
            s_phase = TAOTAO_PHASE_WAKE;
            s_emotion = TAOTAO_EMO_LISTENING;
        } else {
            s_phase = TAOTAO_PHASE_RECORDING;
            s_emotion = TAOTAO_EMO_LISTENING;
        }

        uint8_t *wav = NULL;
        size_t wav_len = 0;
        const int16_t *pcm = NULL;
        size_t samples = 0;
        if (!record_chunk(&wav, &wav_len, &pcm, &samples)) {
            set_error(TAOTAO_ERR_AUDIO, TAOTAO_EMO_SAD);
            vTaskDelay(pdMS_TO_TICKS(800));
            continue;
        }
        if (!pcm_has_speech(pcm, samples)) {
            heap_caps_free(wav);
            continue;
        }

        s_phase = TAOTAO_PHASE_THINKING;
        s_emotion = TAOTAO_EMO_THINKING;
        wake_result_t wr = {0};
        const bool ok = post_wake(wav, wav_len, &wr);
        heap_caps_free(wav);
        if (!ok) {
            set_error(TAOTAO_ERR_HTTP, TAOTAO_EMO_SAD);
            s_conversation = false;
            vTaskDelay(pdMS_TO_TICKS(2000));
            continue;
        }

        ESP_LOGI(TAG, "wake result text='%s' wake=%d end=%d conv=%d force=%d",
                 wr.text, wr.wake, wr.end, s_conversation, s_force_wake);
        if (!s_conversation) {
            if (wr.wake || s_force_wake) {
                s_force_wake = false;
                s_conversation = true;
                ESP_LOGI(TAG, "WAKE: %s", wr.text);
                s_emotion = TAOTAO_EMO_HAPPY;
                s_phase = TAOTAO_PHASE_SPEAKING;
                play_asset(wake_ack_wav_start, wake_ack_wav_end);
                s_phase = TAOTAO_PHASE_RECORDING;
                s_emotion = TAOTAO_EMO_LISTENING;
                vTaskDelay(pdMS_TO_TICKS(1500));
            }
            continue;
        }

        if (wr.end) {
            ESP_LOGI(TAG, "END: %s", wr.text);
            s_emotion = TAOTAO_EMO_SAD;
            s_phase = TAOTAO_PHASE_SPEAKING;
            play_asset(goodbye_wav_start, goodbye_wav_end);
            s_conversation = false;
            s_emotion = TAOTAO_EMO_NEUTRAL;
            s_phase = TAOTAO_PHASE_WAKE;
            vTaskDelay(pdMS_TO_TICKS(600));
            continue;
        }

        if (!wr.text[0]) continue;
        chat_result_t cr = {0};
        if (!post_text(wr.text, &cr)) {
            set_error(TAOTAO_ERR_HTTP, TAOTAO_EMO_SAD);
            s_conversation = false;
            vTaskDelay(pdMS_TO_TICKS(2000));
            continue;
        }
        ESP_LOGI(TAG, "CHAT text='%s' user=%s assistant=%s reply='%s'",
                 wr.text, cr.user_emotion, cr.assistant_emotion, cr.reply);
        if (!play_reply(&cr)) {
            s_conversation = false;
            vTaskDelay(pdMS_TO_TICKS(1500));
            continue;
        }
        vTaskDelay(pdMS_TO_TICKS(600));
    }
}

void taotao_service_start(void)
{
    if (s_started) return;
    s_paused = false;
    if (xTaskCreate(taotao_task, "taotao_chat", 12288, NULL, 5, &s_task) != pdPASS) {
        ESP_LOGE(TAG, "task alloc failed");
        return;
    }
    s_started = true;
}

void taotao_service_talk(void)
{
    if (!s_started) return;
    s_force_wake = true;
    s_paused = false;
}

void taotao_service_interrupt(void)
{
    sdgoods_audio_abort();
    s_paused = true;
    s_conversation = false;
    s_force_wake = false;
    s_mouth = 0.0f;
    s_has_switch = false;
    s_emotion = TAOTAO_EMO_NEUTRAL;
    s_phase = TAOTAO_PHASE_WAKE;
}

void taotao_service_resume(void)
{
    if (!s_started) return;
    s_paused = false;
    s_conversation = false;
    s_force_wake = false;
    s_error = TAOTAO_ERR_NONE;
    s_phase = TAOTAO_PHASE_WAKE;
    s_emotion = TAOTAO_EMO_LISTENING;
}

void taotao_service_snapshot(taotao_snapshot_t *out)
{
    if (!out) return;
    out->phase = s_phase;
    out->emotion = s_emotion;
    out->error = s_error;
    out->mouth = s_mouth;
    out->affection = s_affection;
    out->wifi_connected = s_wifi_ok || sdgoods_wifi_is_connected();
}
