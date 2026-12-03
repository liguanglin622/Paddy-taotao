/*
 * 桃桃 · 情感交互固件
 * 圆屏角色渲染器：九宫格原图表情 + 颜文字贴纸 + 情绪动作
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include "esp_err.h"
#include "lvgl.h"
#include "taotao_service.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 首次开机把表情卡与颜文字写入 /appdata/TAOTAOAI/，幂等。 */
esp_err_t taotao_face_prepare(void);

/* 在当前屏幕创建角色层。 */
void taotao_face_create(lv_obj_t *parent);

/* 每帧调用：淡入淡出、呼吸、倾听波纹、思考点、说话律动。 */
void taotao_face_tick(const taotao_snapshot_t *snapshot);

#ifdef __cplusplus
}
#endif
