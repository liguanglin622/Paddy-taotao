/*
 * 桃桃 · 情感交互固件
 * 对话状态机与后端客户端（应用层）
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    TAOTAO_EMO_NEUTRAL = 0,
    TAOTAO_EMO_LISTENING,
    TAOTAO_EMO_THINKING,
    TAOTAO_EMO_HAPPY,
    TAOTAO_EMO_SHY,
    TAOTAO_EMO_ANGRY,
    TAOTAO_EMO_SAD,
    TAOTAO_EMO_SURPRISED,
    TAOTAO_EMO_EXCITED,
    TAOTAO_EMO_PLAYFUL,
} taotao_emotion_t;

typedef enum {
    TAOTAO_PHASE_IDLE = 0,
    TAOTAO_PHASE_CONNECTING,
    TAOTAO_PHASE_RECORDING,
    TAOTAO_PHASE_THINKING,
    TAOTAO_PHASE_FEELING,
    TAOTAO_PHASE_SPEAKING,
    TAOTAO_PHASE_ERROR,
    TAOTAO_PHASE_WAKE,
} taotao_phase_t;

typedef enum {
    TAOTAO_ERR_NONE = 0,
    TAOTAO_ERR_WIFI,
    TAOTAO_ERR_HTTP,
    TAOTAO_ERR_AUDIO,
    TAOTAO_ERR_BUSY,
} taotao_error_t;

typedef struct {
    taotao_phase_t phase;
    taotao_emotion_t emotion;
    taotao_error_t error;
    float mouth;
    uint8_t affection;
    bool wifi_connected;
} taotao_snapshot_t;

/* 启动串行对话任务。重复调用安全。 */
void taotao_service_start(void);

/* 轻触角色时调用。空闲/出错时可发起一轮；说话时先停下再听。 */
void taotao_service_talk(void);

/* 中断当前录音或播放（顶部菜单/退出时使用）。同时暂停唤醒循环。 */
void taotao_service_interrupt(void);

/* 恢复唤醒循环（控制中心关闭 / 重新进入应用时调用）。 */
void taotao_service_resume(void);

/* UI 只读快照；不阻塞。 */
void taotao_service_snapshot(taotao_snapshot_t *out);

#ifdef __cplusplus
}
#endif
