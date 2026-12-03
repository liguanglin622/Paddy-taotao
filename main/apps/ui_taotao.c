/*
 * 桃桃 · 情感交互固件
 * 圆屏主界面：一张持续变化的角色脸，而不是聊天文本框
 *
 * 本文件派生自谷仓 SDGOODS 开放平台应用模板；平台文件头声明保持不变。
 * SPDX-License-Identifier: Apache-2.0
 */
#include "ui_taotao.h"

#include <stdio.h>

#include "esp_log.h"
#include "lvgl.h"
#include "sdgoods_board.h"
#include "sdgoods_cc.h"
#include "sdgoods_gesture.h"
#include "sdgoods_tap.h"
#include "taotao_face.h"
#include "taotao_service.h"

LV_FONT_DECLARE(si_yuan_black_icon_14);

static const char *TAG = "taotao";
static lv_obj_t *s_scr;
static sdgoods_tap_ctx_t s_face_tap;
static sdgoods_tap_ctx_t s_home_tap;

static void on_face_tap(void *ud)
{
    (void)ud;
    ESP_LOGI(TAG, "tap -> talk");
    taotao_service_talk();
}

static void on_home_tap(void *ud)
{
    (void)ud;
    ESP_LOGI(TAG, "tap -> home");
    taotao_service_interrupt();
    sdgoods_cc_close();
    if (s_scr) {
        lv_scr_load(s_scr);
    }
}

static void on_menu_exit(void)
{
    taotao_service_interrupt();
    s_scr = NULL;
    ESP_LOGI(TAG, "exit");
}

static void on_pause(void)
{
    taotao_service_interrupt();
}

static void on_resume(void)
{
    ESP_LOGI(TAG, "resume");
}

void ui_taotao_start(void)
{
    if (s_scr) {
        lv_scr_load(s_scr);
        return;
    }

    s_scr = lv_obj_create(NULL);
    lv_obj_set_style_bg_color(s_scr, lv_color_hex(0x061018), 0);
    lv_obj_set_style_bg_grad_color(s_scr, lv_color_hex(0x0C2838), 0);
    lv_obj_set_style_bg_grad_dir(s_scr, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_bg_opa(s_scr, LV_OPA_COVER, 0);
    lv_obj_set_style_pad_all(s_scr, 0, 0);
    lv_obj_clear_flag(s_scr, LV_OBJ_FLAG_SCROLLABLE);

    /* 首次开机要把压缩表情卡写到 appdata；给用户一个短状态，不让黑屏显得死机。 */
    lv_obj_t *loading = lv_label_create(s_scr);
    lv_label_set_text(loading, "PREPARING TAOTAO...");
    lv_obj_set_style_text_font(loading, &si_yuan_black_icon_14, 0);
    lv_obj_set_style_text_color(loading, lv_color_hex(0xA9E7FF), 0);
    lv_obj_center(loading);
    lv_scr_load(s_scr);
    lv_refr_now(NULL);

    esp_err_t err = taotao_face_prepare();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "face prepare failed: %s", esp_err_to_name(err));
        lv_label_set_text(loading, "FACE DATA ERROR");
    } else {
        lv_obj_del(loading);
        taotao_face_create(s_scr);
    }

    taotao_service_start();

    /* 平台手势外壳：顶部下滑控制中心、暂停/退出、圆屏导航。 */
    sdgoods_app_shell_bind(s_scr);
    /* 控制中心自己的顶部捕获层：app 外壳那条在部分屏序下会被手势层压住，
     * 这里补一条置顶捕获层，确保顶部下滑一定能开控制中心。 */
    sdgoods_cc_bind(s_scr);
    sdgoods_app_shell_set_exit_cb(on_menu_exit);
    sdgoods_app_shell_set_pause_cb(on_pause);
    sdgoods_app_shell_set_resume_cb(on_resume);

    /* 左上角 HOME：任何状态下回到桃桃主界面（打断说话 / 关掉控制中心 / 回到平静脸）。 */
    lv_obj_t *home = lv_obj_create(s_scr);
    lv_obj_remove_style_all(home);
    lv_obj_set_size(home, 68, 26);
    lv_obj_align(home, LV_ALIGN_TOP_LEFT, 40, 58);
    lv_obj_set_style_bg_color(home, lv_color_hex(0x061018), 0);
    lv_obj_set_style_bg_opa(home, LV_OPA_70, 0);
    lv_obj_set_style_border_width(home, 1, 0);
    lv_obj_set_style_border_color(home, lv_color_hex(0xA9E7FF), 0);
    lv_obj_set_style_border_opa(home, LV_OPA_40, 0);
    lv_obj_set_style_radius(home, LV_RADIUS_CIRCLE, 0);
    lv_obj_clear_flag(home, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_t *home_label = lv_label_create(home);
    lv_label_set_text(home_label, "HOME");
    lv_obj_set_style_text_font(home_label, &si_yuan_black_icon_14, 0);
    lv_obj_set_style_text_color(home_label, lv_color_hex(0xA9E7FF), 0);
    lv_obj_center(home_label);
    sdgoods_tap_bind(home, &s_home_tap, on_home_tap, NULL);

    /* 点按整张脸开始/重试一轮对话。 */
    sdgoods_app_on_tap(s_scr, &s_face_tap, on_face_tap, NULL);

    ESP_LOGI(TAG, "start");
}

void ui_taotao_poll(void)
{
    if (!s_scr) {
        return;
    }
    taotao_snapshot_t snapshot;
    taotao_service_snapshot(&snapshot);
    taotao_face_tick(&snapshot);
}
