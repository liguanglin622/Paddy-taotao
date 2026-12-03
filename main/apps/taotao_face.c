/*
 * 桃桃 · 情感交互固件
 * 圆屏角色渲染器：九宫格原图表情 + 颜文字贴纸 + 情绪动作
 *
 * 角色图完全来自用户提供的九宫格参考图，只做圆形裁切与轻微色温，
 * 不重绘五官。颜文字是预渲染 PNG，因此固件不需要中文字库。
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "taotao_face.h"

#include <errno.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdgoods_app_sdk.h"

#define TAG "taotao_face"
#define APP_ID "TAOTAOAI"
#define FACE_N 10
#define KAO_N 10

LV_FONT_DECLARE(si_yuan_black_icon_14);

#define FACE(name) \
    extern const uint8_t name##_png_start[] asm("_binary_" #name "_png_start"); \
    extern const uint8_t name##_png_end[]   asm("_binary_" #name "_png_end");
FACE(neutral)
FACE(happy)
FACE(shy)
FACE(thinking)
FACE(listening)
FACE(excited)
FACE(playful)
FACE(angry)
FACE(sad)
FACE(surprised)

#define KAO(name) \
    extern const uint8_t kao_##name##_png_start[] asm("_binary_kao_" #name "_png_start"); \
    extern const uint8_t kao_##name##_png_end[]   asm("_binary_kao_" #name "_png_end");
KAO(neutral)
KAO(happy)
KAO(shy)
KAO(thinking)
KAO(listening)
KAO(excited)
KAO(playful)
KAO(angry)
KAO(sad)
KAO(surprised)

typedef struct {
    const char *name;
    const uint8_t *start;
    const uint8_t *end;
} asset_t;

static const asset_t s_face_assets[FACE_N] = {
    {"neutral",   neutral_png_start,   neutral_png_end},
    {"happy",     happy_png_start,     happy_png_end},
    {"shy",       shy_png_start,       shy_png_end},
    {"thinking",  thinking_png_start,  thinking_png_end},
    {"listening", listening_png_start, listening_png_end},
    {"excited",   excited_png_start,   excited_png_end},
    {"playful",   playful_png_start,   playful_png_end},
    {"angry",     angry_png_start,     angry_png_end},
    {"sad",       sad_png_start,       sad_png_end},
    {"surprised", surprised_png_start, surprised_png_end},
};

static const asset_t s_kao_assets[KAO_N] = {
    {"kao_neutral",   kao_neutral_png_start,   kao_neutral_png_end},
    {"kao_happy",     kao_happy_png_start,     kao_happy_png_end},
    {"kao_shy",       kao_shy_png_start,       kao_shy_png_end},
    {"kao_thinking",  kao_thinking_png_start,  kao_thinking_png_end},
    {"kao_listening", kao_listening_png_start, kao_listening_png_end},
    {"kao_excited",   kao_excited_png_start,   kao_excited_png_end},
    {"kao_playful",   kao_playful_png_start,   kao_playful_png_end},
    {"kao_angry",     kao_angry_png_start,     kao_angry_png_end},
    {"kao_sad",       kao_sad_png_start,       kao_sad_png_end},
    {"kao_surprised", kao_surprised_png_start, kao_surprised_png_end},
};

static lv_obj_t *s_stage;
static lv_obj_t *s_face_base;
static lv_obj_t *s_face_front;
static lv_obj_t *s_kao;
static lv_obj_t *s_ring;
static lv_obj_t *s_ring2;
static lv_obj_t *s_status;
static lv_obj_t *s_dot[3];
static lv_obj_t *s_pulse[2];
static lv_obj_t *s_spark[6];

static bool s_assets_ok;
static taotao_emotion_t s_current = TAOTAO_EMO_NEUTRAL;
static taotao_emotion_t s_target = TAOTAO_EMO_NEUTRAL;
static char s_front_path[128];
static char s_kao_path[128];
static uint32_t s_spawn_ms;
static int s_last_status = -1;

static const char *emotion_file(taotao_emotion_t emo)
{
    switch (emo) {
    case TAOTAO_EMO_HAPPY:     return "happy";
    case TAOTAO_EMO_SHY:       return "shy";
    case TAOTAO_EMO_THINKING:  return "thinking";
    case TAOTAO_EMO_LISTENING: return "listening";
    case TAOTAO_EMO_ANGRY:     return "angry";
    case TAOTAO_EMO_SAD:       return "sad";
    case TAOTAO_EMO_SURPRISED: return "surprised";
    case TAOTAO_EMO_EXCITED:   return "excited";
    case TAOTAO_EMO_PLAYFUL:   return "playful";
    case TAOTAO_EMO_NEUTRAL:
    default:                   return "neutral";
    }
}

static void face_path(taotao_emotion_t emo, char *out, size_t cap)
{
    snprintf(out, cap, "A:/appdata/%s/faces/%s.png", APP_ID, emotion_file(emo));
}

static void kao_path(taotao_emotion_t emo, char *out, size_t cap)
{
    snprintf(out, cap, "A:/appdata/%s/kaomoji/kao_%s.png", APP_ID, emotion_file(emo));
}

static bool write_asset(const char *dir, const asset_t *asset)
{
    char path[192];
    snprintf(path, sizeof(path), "%s/%s.png", dir, asset->name);
    const size_t len = (size_t)(asset->end - asset->start);
    struct stat st;
    if (stat(path, &st) == 0 && (size_t)st.st_size == len) {
        return true;
    }
    FILE *f = fopen(path, "wb");
    if (!f) {
        ESP_LOGE(TAG, "open %s failed: errno=%d", path, errno);
        return false;
    }
    const size_t wrote = fwrite(asset->start, 1, len, f);
    const int close_err = fclose(f);
    if (wrote != len || close_err != 0) {
        ESP_LOGE(TAG, "write %s failed (%u/%u)", path, (unsigned)wrote, (unsigned)len);
        return false;
    }
    return true;
}

esp_err_t taotao_face_prepare(void)
{
    char app_dir[80];
    esp_err_t err = sdgoods_appdata_begin(APP_ID, app_dir, sizeof(app_dir));
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "appdata unavailable: %s", esp_err_to_name(err));
        return err;
    }
    char face_dir[112];
    char kao_dir[112];
    snprintf(face_dir, sizeof(face_dir), "%s/faces", app_dir);
    snprintf(kao_dir, sizeof(kao_dir), "%s/kaomoji", app_dir);
    if (mkdir(face_dir, 0777) != 0 && errno != EEXIST) {
        ESP_LOGE(TAG, "mkdir %s failed: errno=%d", face_dir, errno);
        return ESP_FAIL;
    }
    if (mkdir(kao_dir, 0777) != 0 && errno != EEXIST) {
        ESP_LOGE(TAG, "mkdir %s failed: errno=%d", kao_dir, errno);
        return ESP_FAIL;
    }
    for (size_t i = 0; i < FACE_N; i++) {
        if (!write_asset(face_dir, &s_face_assets[i])) {
            return ESP_FAIL;
        }
    }
    for (size_t i = 0; i < KAO_N; i++) {
        if (!write_asset(kao_dir, &s_kao_assets[i])) {
            return ESP_FAIL;
        }
    }
    s_assets_ok = true;
    ESP_LOGI(TAG, "installed %d faces + %d kaomoji in %s", FACE_N, KAO_N, app_dir);
    return ESP_OK;
}

static lv_obj_t *make_blob(lv_obj_t *parent, int size, lv_color_t color, lv_opa_t opa)
{
    lv_obj_t *obj = lv_obj_create(parent);
    lv_obj_remove_style_all(obj);
    lv_obj_set_size(obj, size, size);
    lv_obj_set_style_radius(obj, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(obj, color, 0);
    lv_obj_set_style_bg_opa(obj, opa, 0);
    lv_obj_clear_flag(obj, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
    return obj;
}

static lv_color_t emotion_color(taotao_emotion_t emo)
{
    switch (emo) {
    case TAOTAO_EMO_HAPPY:
    case TAOTAO_EMO_EXCITED:   return lv_color_hex(0xFFD86A);
    case TAOTAO_EMO_SHY:       return lv_color_hex(0xFF9DBB);
    case TAOTAO_EMO_ANGRY:     return lv_color_hex(0xFF5D62);
    case TAOTAO_EMO_SAD:       return lv_color_hex(0x82C8FF);
    case TAOTAO_EMO_LISTENING: return lv_color_hex(0x77F2DF);
    case TAOTAO_EMO_THINKING:  return lv_color_hex(0xC6A7FF);
    case TAOTAO_EMO_SURPRISED: return lv_color_hex(0xFFB657);
    case TAOTAO_EMO_PLAYFUL:   return lv_color_hex(0xFFA8C7);
    default:                   return lv_color_hex(0xA9E7FF);
    }
}

static void apply_palette(taotao_emotion_t emo)
{
    lv_color_t c = emotion_color(emo);
    if (s_ring) {
        lv_obj_set_style_border_color(s_ring, c, 0);
    }
    if (s_status) {
        lv_obj_set_style_text_color(s_status, c, 0);
        lv_obj_set_style_border_color(s_status, c, 0);
    }
}

static void animate_opa(void *obj, int32_t value)
{
    lv_obj_set_style_img_opa((lv_obj_t *)obj, (lv_opa_t)value, 0);
}

static void crossfade_done(lv_anim_t *a)
{
    (void)a;
    lv_img_set_src(s_face_base, s_front_path);
    lv_obj_set_style_img_opa(s_face_base, LV_OPA_COVER, 0);
    lv_obj_add_flag(s_face_front, LV_OBJ_FLAG_HIDDEN);
    s_current = s_target;
}

static void show_emotion(taotao_emotion_t emo)
{
    if (!s_face_base || emo == s_target) {
        return;
    }
    s_target = emo;
    apply_palette(emo);
    if (!s_assets_ok) {
        return;
    }
    kao_path(emo, s_kao_path, sizeof(s_kao_path));
    if (s_kao) {
        lv_img_set_src(s_kao, s_kao_path);
    }

    lv_anim_del(s_face_front, NULL);
    face_path(emo, s_front_path, sizeof(s_front_path));
    lv_img_set_src(s_face_front, s_front_path);
    lv_obj_set_style_img_opa(s_face_front, LV_OPA_TRANSP, 0);
    lv_obj_clear_flag(s_face_front, LV_OBJ_FLAG_HIDDEN);

    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, s_face_front);
    lv_anim_set_values(&a, LV_OPA_TRANSP, LV_OPA_COVER);
    lv_anim_set_time(&a, 260);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
    lv_anim_set_exec_cb(&a, animate_opa);
    lv_anim_set_ready_cb(&a, crossfade_done);
    lv_anim_start(&a);
}

static int status_id(taotao_phase_t phase, taotao_error_t err)
{
    if (phase == TAOTAO_PHASE_ERROR) {
        return 100 + (int)err;
    }
    return (int)phase;
}

static void update_status(taotao_phase_t phase, taotao_error_t err)
{
    if (!s_status) {
        return;
    }
    const int id = status_id(phase, err);
    if (id == s_last_status) {
        return;
    }
    s_last_status = id;
    const char *text = "TAP TO TALK";
    switch (phase) {
    case TAOTAO_PHASE_CONNECTING: text = "CONNECTING"; break;
    case TAOTAO_PHASE_RECORDING:  text = "LISTENING 5s"; break;
    case TAOTAO_PHASE_THINKING:   text = "THINKING"; break;
    case TAOTAO_PHASE_FEELING:    text = "I FEEL YOU"; break;
    case TAOTAO_PHASE_SPEAKING:   text = "SPEAKING"; break;
    case TAOTAO_PHASE_ERROR:
        text = err == TAOTAO_ERR_WIFI ? "WI-FI - OPEN MENU" :
               err == TAOTAO_ERR_HTTP ? "TAP TO RETRY" :
               err == TAOTAO_ERR_BUSY ? "WAIT A MOMENT" : "AUDIO ERROR";
        break;
    default: break;
    }
    lv_label_set_text(s_status, text);
}

void taotao_face_create(lv_obj_t *parent)
{
    s_spawn_ms = lv_tick_get();
    s_last_status = -1;

    s_stage = lv_obj_create(parent);
    lv_obj_remove_style_all(s_stage);
    lv_obj_set_size(s_stage, 360, 360);
    lv_obj_align(s_stage, LV_ALIGN_CENTER, 0, -6);
    lv_obj_clear_flag(s_stage, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);

    s_face_base = lv_img_create(s_stage);
    lv_obj_clear_flag(s_face_base, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_center(s_face_base);

    s_face_front = lv_img_create(s_stage);
    lv_obj_clear_flag(s_face_front, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_center(s_face_front);
    lv_obj_add_flag(s_face_front, LV_OBJ_FLAG_HIDDEN);

    if (s_assets_ok) {
        char path[128];
        face_path(TAOTAO_EMO_NEUTRAL, path, sizeof(path));
        lv_img_set_src(s_face_base, path);
        kao_path(TAOTAO_EMO_NEUTRAL, path, sizeof(path));
        s_kao = lv_img_create(parent);
        lv_obj_clear_flag(s_kao, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
        lv_img_set_src(s_kao, path);
        lv_obj_align(s_kao, LV_ALIGN_BOTTOM_MID, 0, -12);
    }

    s_ring2 = make_blob(parent, 348, lv_color_white(), LV_OPA_TRANSP);
    lv_obj_set_style_border_width(s_ring2, 1, 0);
    lv_obj_set_style_border_color(s_ring2, lv_color_hex(0xFFFFFF), 0);
    lv_obj_set_style_border_opa(s_ring2, LV_OPA_20, 0);
    lv_obj_center(s_ring2);

    s_ring = make_blob(parent, 356, lv_color_white(), LV_OPA_TRANSP);
    lv_obj_set_style_border_width(s_ring, 2, 0);
    lv_obj_center(s_ring);
    lv_obj_move_background(s_ring2);
    lv_obj_move_background(s_ring);

    for (int i = 0; i < 2; i++) {
        s_pulse[i] = make_blob(parent, 300, lv_color_white(), LV_OPA_TRANSP);
        lv_obj_set_style_border_width(s_pulse[i], 2, 0);
        lv_obj_set_style_border_color(s_pulse[i], lv_color_hex(0x77F2DF), 0);
        lv_obj_add_flag(s_pulse[i], LV_OBJ_FLAG_HIDDEN);
    }
    for (int i = 0; i < 3; i++) {
        s_dot[i] = make_blob(parent, 9, lv_color_white(), LV_OPA_COVER);
        lv_obj_add_flag(s_dot[i], LV_OBJ_FLAG_HIDDEN);
    }
    for (int i = 0; i < 6; i++) {
        s_spark[i] = make_blob(parent, 8 + (i % 3) * 3,
                               i % 2 ? lv_color_hex(0xFFD86A) : lv_color_hex(0xFFA8C7),
                               LV_OPA_80);
        lv_obj_add_flag(s_spark[i], LV_OBJ_FLAG_HIDDEN);
    }

    s_status = lv_label_create(parent);
    lv_label_set_text(s_status, "TAP TO TALK");
    lv_obj_set_style_text_font(s_status, &si_yuan_black_icon_14, 0);
    lv_obj_set_style_text_color(s_status, lv_color_white(), 0);
    lv_obj_set_style_bg_color(s_status, lv_color_hex(0x061018), 0);
    lv_obj_set_style_bg_opa(s_status, LV_OPA_70, 0);
    lv_obj_set_style_radius(s_status, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_border_width(s_status, 1, 0);
    lv_obj_set_style_border_opa(s_status, LV_OPA_50, 0);
    lv_obj_set_style_pad_hor(s_status, 15, 0);
    lv_obj_set_style_pad_ver(s_status, 5, 0);
    lv_obj_align(s_status, LV_ALIGN_TOP_MID, 0, 8);

    apply_palette(TAOTAO_EMO_NEUTRAL);
    update_status(TAOTAO_PHASE_IDLE, TAOTAO_ERR_NONE);
}

void taotao_face_tick(const taotao_snapshot_t *snapshot)
{
    if (!s_stage || !snapshot) {
        return;
    }
    const uint32_t now = lv_tick_get();
    const float t = (float)(now - s_spawn_ms) / 1000.0f;

    if (snapshot->emotion != s_target) {
        show_emotion(snapshot->emotion);
    }
    update_status(snapshot->phase, snapshot->error);

    /* breathing: the whole portrait gently scales and floats */
    const int zoom = 256 + (int)(sinf(t * 1.9f) * 2.0f);
    lv_img_set_zoom(s_face_base, (uint16_t)zoom);
    lv_img_set_zoom(s_face_front, (uint16_t)zoom);

    float bob = sinf(t * 1.7f) * 1.4f;
    int dx = 0;
    if (snapshot->phase == TAOTAO_PHASE_SPEAKING) {
        bob += sinf(t * 12.0f) * (0.7f + snapshot->mouth * 2.2f);
    }
    switch (snapshot->emotion) {
    case TAOTAO_EMO_HAPPY:
    case TAOTAO_EMO_EXCITED:
        bob -= fabsf(sinf(t * 3.4f)) * 5.0f;
        break;
    case TAOTAO_EMO_ANGRY:
        dx = (int)(sinf(t * 25.0f) * 2.4f);
        break;
    case TAOTAO_EMO_SHY:
        dx = (int)(sinf(t * 1.2f) * 3.5f);
        break;
    case TAOTAO_EMO_SAD:
        bob += 2.8f;
        break;
    case TAOTAO_EMO_THINKING:
        bob += sinf(t * 0.9f) * 1.5f;
        break;
    default:
        break;
    }
    lv_obj_align(s_stage, LV_ALIGN_CENTER, dx, -6 + (int)bob);

    /* ring: slow mood pulse, faster while she speaks */
    const float ring_speed = snapshot->phase == TAOTAO_PHASE_SPEAKING ? 5.0f : 1.6f;
    int alpha = (int)(150 + 80 * sinf(t * ring_speed));
    if (alpha < 45) alpha = 45;
    lv_obj_set_style_border_opa(s_ring, (lv_opa_t)alpha, 0);

    /* kaomoji sticker floats a little, like a speech bubble */
    if (s_kao) {
        lv_obj_align(s_kao, LV_ALIGN_BOTTOM_MID, 0, -12 + (int)(sinf(t * 1.5f) * 2.0f));
    }

    /* listening ripples */
    for (int i = 0; i < 2; i++) {
        if (snapshot->phase == TAOTAO_PHASE_RECORDING) {
            lv_obj_clear_flag(s_pulse[i], LV_OBJ_FLAG_HIDDEN);
            int size = 286 + ((int)(t * 70.0f) + i * 36) % 70;
            lv_obj_set_size(s_pulse[i], size, size);
            lv_obj_align(s_pulse[i], LV_ALIGN_CENTER, 0, 8);
            lv_obj_set_style_border_opa(s_pulse[i], (lv_opa_t)(160 - (size - 286) * 2), 0);
        } else {
            lv_obj_add_flag(s_pulse[i], LV_OBJ_FLAG_HIDDEN);
        }
    }

    /* thinking dots */
    for (int i = 0; i < 3; i++) {
        if (snapshot->phase == TAOTAO_PHASE_THINKING) {
            lv_obj_clear_flag(s_dot[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_set_pos(s_dot[i], 272 + i * 14, 58 - i * 6);
            const int phase = (int)(t * 4.0f) % 6;
            lv_obj_set_style_bg_opa(s_dot[i],
                (phase == i || phase == i + 3) ? LV_OPA_COVER : LV_OPA_20, 0);
        } else {
            lv_obj_add_flag(s_dot[i], LV_OBJ_FLAG_HIDDEN);
        }
    }

    /* tiny sparks for the bright emotions */
    static const int spark_pos[6][2] = {{48, 92}, {304, 120}, {64, 250}, {296, 262}, {110, 44}, {252, 50}};
    const bool spark_on = snapshot->phase == TAOTAO_PHASE_SPEAKING ||
                          snapshot->emotion == TAOTAO_EMO_HAPPY ||
                          snapshot->emotion == TAOTAO_EMO_EXCITED ||
                          snapshot->emotion == TAOTAO_EMO_SHY;
    for (int i = 0; i < 6; i++) {
        if (spark_on) {
            lv_obj_clear_flag(s_spark[i], LV_OBJ_FLAG_HIDDEN);
            const int off = (int)(sinf(t * 2.6f + i) * 4.0f);
            lv_obj_set_pos(s_spark[i], spark_pos[i][0], spark_pos[i][1] + off);
            lv_obj_set_style_bg_opa(s_spark[i], (i % 2) ? LV_OPA_70 : LV_OPA_40, 0);
        } else {
            lv_obj_add_flag(s_spark[i], LV_OBJ_FLAG_HIDDEN);
        }
    }
    (void)s_current;
}
