/*
 * 桃桃 · 情感交互固件
 * 对话状态机 / Wi-Fi / 录音上传 / TTS 播放 / 先安抚后回答
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "taotao_service.h"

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
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "sdkconfig.h"
#include "sdgoods_app_sdk.h"
#include "sdgoods_audio.h"
#include "sdgoods_wifi.h"

#define TAG "taotao_svc"
#define MAX_JSON_BYTES    (16 * 1024)
#define MAX_AUDIO_BYTES   (2 * 1024 * 1024)
#define FEELING_HOLD_MS   800

static SemaphoreHandle_t s_wake;
static TaskHandle_t s_task;
static volatile taotao_phase_t s_phase = TAOTAO_PHASE_IDLE;
static volatile taotao_emotion_t s_emotion = TAOTAO_EMO_NEUTRAL;
static volatile taotao_error_t s_error = TAOTAO_ERR_NONE;
static volatile float s_mouth;
static volatile uint8_t s_affection = 50;
static volatile bool s_wifi_ok;
static bool s_started;

/* While the comfort sentence is playing, keep the "I feel you" face; switch
 * to her own reply expression exactly when the comfort clip ends. */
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
    int comfort_ms;
} chat_result_t;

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
    if (!s || !s[0]) {
        return TAOTAO_EMO_NEUTRAL;
    }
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
    if (!wav) {
        return NULL;
    }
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
    if (!base || !base[0]) {
        return false;
    }
    int n = snprintf(out, out_len, "%s%s", base, path);
    return n > 0 && (size_t)n < out_len;
}

static esp_err_t post_audio(const uint8_t *wav, size_t wav_len, chat_result_t *result)
{
    char url[320];
    if (!backend_url(url, sizeof(url), "/api/v1/device/chat")) {
        ESP_LOGE(TAG, "backend URL is empty");
        return ESP_ERR_INVALID_ARG;
    }

    esp_http_client_config_t cfg = {
        .url = url,
        .method = HTTP_METHOD_POST,
        .timeout_ms = 120000,
        .crt_bundle_attach = esp_crt_bundle_attach,
        .buffer_size = 2048,
    };
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (!client) {
        return ESP_ERR_NO_MEM;
    }

    char device_id[32];
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    snprintf(device_id, sizeof(device_id), "SDG02-%02X%02X%02X", mac[3], mac[4], mac[5]);
    char auth[96];
    snprintf(auth, sizeof(auth), "Bearer %s", CONFIG_TAOTAOAI_DEVICE_TOKEN);

    esp_http_client_set_header(client, "Content-Type", "audio/wav");
    esp_http_client_set_header(client, "X-Device-Id", device_id);
    esp_http_client_set_header(client, "Authorization", auth);

    char *json = heap_caps_malloc(MAX_JSON_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!json) {
        esp_http_client_cleanup(client);
        return ESP_ERR_NO_MEM;
    }

    /* 手动 open/write/fetch/read：esp_http_client_perform() 会把响应体读空丢弃，
     * 之后再 read_response() 只能拿到 0 字节。 */
    esp_err_t err = esp_http_client_open(client, (int)wav_len);
    int n = 0;
    int status = 0;
    if (err == ESP_OK) {
        int sent = 0;
        while (sent < (int)wav_len) {
            int w = esp_http_client_write(client, (const char *)wav + sent, (int)wav_len - sent);
            if (w <= 0) {
                err = ESP_FAIL;
                break;
            }
            sent += w;
        }
    }
    if (err == ESP_OK) {
        esp_http_client_fetch_headers(client);
        status = esp_http_client_get_status_code(client);
        if (status == 200) {
            while (n < MAX_JSON_BYTES - 1) {
                int r = esp_http_client_read(client, json + n, MAX_JSON_BYTES - 1 - n);
                if (r <= 0) {
                    break;
                }
                n += r;
            }
        }
    }
    esp_http_client_close(client);
    esp_http_client_cleanup(client);

    if (err != ESP_OK || status != 200 || n <= 0) {
        ESP_LOGE(TAG, "chat failed: err=%s status=%d bytes=%d", esp_err_to_name(err), status, n);
        heap_caps_free(json);
        return err != ESP_OK ? err : ESP_FAIL;
    }
    json[n] = '\0';

    cJSON *root = cJSON_Parse(json);
    heap_caps_free(json);
    if (!root) {
        return ESP_ERR_INVALID_RESPONSE;
    }

    const cJSON *item = cJSON_GetObjectItemCaseSensitive(root, "reply");
    if (cJSON_IsString(item)) {
        snprintf(result->reply, sizeof(result->reply), "%s", item->valuestring);
    }
    item = cJSON_GetObjectItemCaseSensitive(root, "comfort");
    if (cJSON_IsString(item)) {
        snprintf(result->comfort, sizeof(result->comfort), "%s", item->valuestring);
    }
    item = cJSON_GetObjectItemCaseSensitive(root, "user_emotion");
    if (cJSON_IsString(item)) {
        snprintf(result->user_emotion, sizeof(result->user_emotion), "%s", item->valuestring);
    }
    item = cJSON_GetObjectItemCaseSensitive(root, "assistant_emotion");
    if (cJSON_IsString(item)) {
        snprintf(result->assistant_emotion, sizeof(result->assistant_emotion), "%s", item->valuestring);
    }
    item = cJSON_GetObjectItemCaseSensitive(root, "audio_url");
    if (cJSON_IsString(item)) {
        snprintf(result->audio_url, sizeof(result->audio_url), "%s", item->valuestring);
    }
    item = cJSON_GetObjectItemCaseSensitive(root, "comfort_ms");
    if (cJSON_IsNumber(item)) {
        result->comfort_ms = item->valueint;
    }
    item = cJSON_GetObjectItemCaseSensitive(root, "affection");
    if (cJSON_IsNumber(item)) {
        int value = item->valueint;
        if (value < 0) value = 0;
        if (value > 100) value = 100;
        s_affection = (uint8_t)value;
    }
    cJSON_Delete(root);

    return result->audio_url[0] ? ESP_OK : ESP_ERR_INVALID_RESPONSE;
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
    if (!client) {
        return ESP_ERR_NO_MEM;
    }
    if (esp_http_client_open(client, 0) != ESP_OK) {
        esp_http_client_cleanup(client);
        return ESP_FAIL;
    }
    const int64_t announced = esp_http_client_fetch_headers(client);
    if (esp_http_client_get_status_code(client) != 200 || announced <= 0 ||
        announced > MAX_AUDIO_BYTES) {
        ESP_LOGE(TAG, "audio GET status=%d len=%lld",
                 esp_http_client_get_status_code(client), (long long)announced);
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
        if (r <= 0) {
            break;
        }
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
        ESP_LOGW(TAG, "no Wi-Fi: use the control center network page or menuconfig");
        s_wifi_ok = false;
        return false;
    }
    ESP_LOGI(TAG, "connecting Wi-Fi '%s'", ssid);
    esp_err_t err = sdgoods_wifi_connect(ssid, pass);
    s_wifi_ok = (err == ESP_OK);
    return s_wifi_ok;
}

static void run_turn(void)
{
    set_phase(TAOTAO_PHASE_CONNECTING);
    s_error = TAOTAO_ERR_NONE;
    s_emotion = TAOTAO_EMO_LISTENING;
    s_mouth = 0.0f;
    s_has_switch = false;

    if (!connect_wifi()) {
        set_error(TAOTAO_ERR_WIFI, TAOTAO_EMO_SAD);
        return;
    }
    set_phase(TAOTAO_PHASE_RECORDING);
    s_emotion = TAOTAO_EMO_LISTENING;
    esp_err_t err = sdgoods_audio_record();
    if (err != ESP_OK) {
        set_error(TAOTAO_ERR_AUDIO, TAOTAO_EMO_SAD);
        return;
    }

    size_t samples = 0;
    const int16_t *pcm = sdgoods_audio_record_data(&samples);
    if (!pcm || samples == 0) {
        set_error(TAOTAO_ERR_AUDIO, TAOTAO_EMO_SAD);
        return;
    }
    size_t wav_len = 0;
    uint8_t *wav = make_wav(pcm, samples, &wav_len);
    if (!wav) {
        set_error(TAOTAO_ERR_AUDIO, TAOTAO_EMO_SAD);
        return;
    }

    set_phase(TAOTAO_PHASE_THINKING);
    s_emotion = TAOTAO_EMO_THINKING;

    chat_result_t result = {0};
    err = post_audio(wav, wav_len, &result);
    heap_caps_free(wav);
    if (err != ESP_OK) {
        set_error(TAOTAO_ERR_HTTP, TAOTAO_EMO_SAD);
        return;
    }
    ESP_LOGI(TAG, "emotion user=%s assistant=%s comfort=%dms reply='%s'",
             result.user_emotion, result.assistant_emotion, result.comfort_ms, result.reply);

    /* 先让她演出“我听懂了”的脸，再进入回答。 */
    taotao_emotion_t user_emo = parse_emotion(result.user_emotion);
    taotao_emotion_t assist_emo = parse_emotion(result.assistant_emotion);
    s_emotion = user_emo;
    s_phase = TAOTAO_PHASE_FEELING;
    vTaskDelay(pdMS_TO_TICKS(FEELING_HOLD_MS));

    uint8_t *audio = NULL;
    size_t audio_len = 0;
    err = download_audio(result.audio_url, &audio, &audio_len);
    if (err != ESP_OK) {
        set_error(TAOTAO_ERR_HTTP, TAOTAO_EMO_SAD);
        return;
    }

    s_emotion = result.comfort_ms > 250 ? user_emo : assist_emo;
    s_switch_emotion = assist_emo;
    s_has_switch = result.comfort_ms > 250;
    s_switch_at_ms = (uint32_t)result.comfort_ms;
    s_speak_start_ms = xTaskGetTickCount();
    s_phase = TAOTAO_PHASE_SPEAKING;

    esp_err_t play_err = sdgoods_audio_play_wav(audio, audio_len, audio_level_cb, NULL);
    heap_caps_free(audio);
    s_mouth = 0.0f;
    s_has_switch = false;

    if (play_err != ESP_OK) {
        set_error(TAOTAO_ERR_AUDIO, TAOTAO_EMO_SAD);
        return;
    }
    s_emotion = TAOTAO_EMO_NEUTRAL;
    s_phase = TAOTAO_PHASE_IDLE;
}

static void taotao_task(void *arg)
{
    (void)arg;
    for (;;) {
        if (xSemaphoreTake(s_wake, portMAX_DELAY) == pdTRUE) {
            run_turn();
        }
    }
}

void taotao_service_start(void)
{
    if (s_started) {
        return;
    }
    s_wake = xSemaphoreCreateBinary();
    if (!s_wake) {
        ESP_LOGE(TAG, "semaphore alloc failed");
        return;
    }
    if (xTaskCreate(taotao_task, "taotao_chat", 10240, NULL, 5, &s_task) != pdPASS) {
        ESP_LOGE(TAG, "task alloc failed");
        return;
    }
    s_started = true;
}

void taotao_service_talk(void)
{
    if (!s_started) {
        return;
    }
    if (s_phase != TAOTAO_PHASE_IDLE && s_phase != TAOTAO_PHASE_ERROR) {
        if (s_phase == TAOTAO_PHASE_SPEAKING) {
            sdgoods_audio_abort();
            s_mouth = 0.0f;
            s_has_switch = false;
            s_phase = TAOTAO_PHASE_IDLE;
        } else {
            return;
        }
    }
    s_error = TAOTAO_ERR_NONE;
    s_phase = TAOTAO_PHASE_CONNECTING;
    xSemaphoreGive(s_wake);
}

void taotao_service_interrupt(void)
{
    sdgoods_audio_abort();
    s_mouth = 0.0f;
    s_has_switch = false;
    s_emotion = TAOTAO_EMO_NEUTRAL;
    s_phase = TAOTAO_PHASE_IDLE;
}

void taotao_service_snapshot(taotao_snapshot_t *out)
{
    if (!out) {
        return;
    }
    out->phase = s_phase;
    out->emotion = s_emotion;
    out->error = s_error;
    out->mouth = s_mouth;
    out->affection = s_affection;
    out->wifi_connected = s_wifi_ok || sdgoods_wifi_is_connected();
}
