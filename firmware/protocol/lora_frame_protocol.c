/**
 * @file lora_frame_protocol.c
 * @brief Implementation of frozen 36-byte Little-Endian V1.1 protocol, DZ/T 0450 handler & Cloud ACK parser
 */

#include "lora_frame_protocol.h"
#include <string.h>
#include <stdlib.h>
#include <stdio.h>

static void put_le16(uint8_t *dst, uint16_t v) {
    dst[0] = (uint8_t)(v & 0xFFU);
    dst[1] = (uint8_t)((v >> 8) & 0xFFU);
}

static void put_le32(uint8_t *dst, uint32_t v) {
    dst[0] = (uint8_t)(v & 0xFFUL);
    dst[1] = (uint8_t)((v >> 8) & 0xFFUL);
    dst[2] = (uint8_t)((v >> 16) & 0xFFUL);
    dst[3] = (uint8_t)((v >> 24) & 0xFFUL);
}

static uint16_t get_le16(const uint8_t *src) {
    return (uint16_t)((uint16_t)src[0] | ((uint16_t)src[1] << 8));
}

static uint32_t get_le32(const uint8_t *src) {
    return ((uint32_t)src[0]) |
           ((uint32_t)src[1] << 8) |
           ((uint32_t)src[2] << 16) |
           ((uint32_t)src[3] << 24);
}

uint16_t xf_crc16_modbus(const uint8_t *data, size_t len) {
    uint16_t crc = 0xFFFFU;
    for (size_t i = 0; i < len; ++i) {
        crc ^= (uint16_t)data[i];
        for (uint8_t bit = 0; bit < 8U; ++bit) {
            if ((crc & 0x0001U) != 0U) {
                crc = (uint16_t)((crc >> 1U) ^ 0xA001U);
            } else {
                crc >>= 1U;
            }
        }
    }
    return crc;
}

bool xf_validate_rf_compliance(uint32_t freq_hz, int8_t tx_power_dbm, uint16_t airtime_ms) {
    if (freq_hz < XF_LORA_FREQ_MIN_HZ || freq_hz > XF_LORA_FREQ_MAX_HZ) {
        return false;
    }
    if (tx_power_dbm > XF_LORA_MAX_TX_POWER_DBM) {
        return false;
    }
    if (airtime_ms > XF_LORA_MAX_AIRTIME_MS) {
        return false;
    }
    return true;
}

void xf_encode_uplink_le36(const xf_lora_uplink_frame_t *src, uint8_t out_wire[XF_UPLINK_FRAME_SIZE]) {
    if (src == NULL || out_wire == NULL) {
        return;
    }
    put_le16(&out_wire[0],  XF_FRAME_MAGIC);
    out_wire[2] = XF_PROTO_VERSION;
    out_wire[3] = src->msg_type;
    put_le16(&out_wire[4],  src->node_id);
    put_le16(&out_wire[6],  src->seq_num);
    put_le32(&out_wire[8],  src->trigger_ms_of_day);
    put_le32(&out_wire[12], (uint32_t)src->crack_0p01mm);
    put_le32(&out_wire[16], (uint32_t)src->vel_0p1mm_d);
    put_le16(&out_wire[20], (uint16_t)src->tilt_x_0p01deg);
    put_le16(&out_wire[22], (uint16_t)src->tilt_y_0p01deg);
    put_le16(&out_wire[24], src->pga_mg);
    out_wire[26] = src->dom_freq_0p5hz;
    out_wire[27] = src->state_flags;
    out_wire[28] = src->vbat_0p1v;
    out_wire[29] = src->blast_reject_cnt;
    out_wire[30] = src->decay_ratio_pct;
    put_le16(&out_wire[31], src->ms_event_cnt);
    out_wire[33] = src->ext_flags;

    uint16_t crc = xf_crc16_modbus(out_wire, XF_UPLINK_FRAME_SIZE - 2U);
    put_le16(&out_wire[34], crc);
}

bool xf_decode_uplink_le36(const uint8_t wire[XF_UPLINK_FRAME_SIZE], xf_lora_uplink_frame_t *out_frame) {
    if (wire == NULL || out_frame == NULL) {
        return false;
    }
    uint16_t magic = get_le16(&wire[0]);
    uint8_t  ver   = wire[2];
    if (magic != XF_FRAME_MAGIC || ver != XF_PROTO_VERSION) {
        return false;
    }
    uint16_t rx_crc   = get_le16(&wire[34]);
    uint16_t calc_crc = xf_crc16_modbus(wire, XF_UPLINK_FRAME_SIZE - 2U);
    if (rx_crc != calc_crc) {
        return false;
    }

    out_frame->magic             = magic;
    out_frame->proto_ver         = ver;
    out_frame->msg_type          = wire[3];
    out_frame->node_id           = get_le16(&wire[4]);
    out_frame->seq_num           = get_le16(&wire[6]);
    out_frame->trigger_ms_of_day = get_le32(&wire[8]);
    out_frame->crack_0p01mm      = (int32_t)get_le32(&wire[12]);
    out_frame->vel_0p1mm_d       = (int32_t)get_le32(&wire[16]);
    out_frame->tilt_x_0p01deg    = (int16_t)get_le16(&wire[20]);
    out_frame->tilt_y_0p01deg    = (int16_t)get_le16(&wire[22]);
    out_frame->pga_mg            = get_le16(&wire[24]);
    out_frame->dom_freq_0p5hz    = wire[26];
    out_frame->state_flags       = wire[27];
    out_frame->vbat_0p1v         = wire[28];
    out_frame->blast_reject_cnt  = wire[29];
    out_frame->decay_ratio_pct   = wire[30];
    out_frame->ms_event_cnt      = get_le16(&wire[31]);
    out_frame->ext_flags         = wire[33];
    out_frame->crc16             = rx_crc;
    return true;
}

void xf_pack_uplink_frame(xf_lora_uplink_frame_t *frame) {
    if (frame == NULL) {
        return;
    }
    uint8_t wire[XF_UPLINK_FRAME_SIZE];
    xf_encode_uplink_le36(frame, wire);
    (void)xf_decode_uplink_le36(wire, frame);
}

bool xf_verify_uplink_frame(const xf_lora_uplink_frame_t *frame) {
    if (frame == NULL || frame->magic != XF_FRAME_MAGIC || frame->proto_ver != XF_PROTO_VERSION) {
        return false;
    }
    uint8_t wire[XF_UPLINK_FRAME_SIZE];
    xf_encode_uplink_le36(frame, wire);
    uint16_t calc_crc = get_le16(&wire[34]);
    return (calc_crc == frame->crc16);
}

static bool extract_kv_param(const char *src, const char *key, char *out_val, size_t out_max) {
    size_t key_len = strlen(key);
    const char *p = src;
    while ((p = strstr(p, key)) != NULL) {
        bool valid_prefix = (p == src) || (*(p - 1) == '$') || (*(p - 1) == '&') || (*(p - 1) == ' ');
        if (valid_prefix && p[key_len] == '=') {
            const char *val_start = p + key_len + 1;
            size_t i = 0;
            while (val_start[i] != '\0' && val_start[i] != '&' && val_start[i] != ';' && i + 1 < out_max) {
                out_val[i] = val_start[i];
                ++i;
            }
            out_val[i] = '\0';
            return (i > 0);
        }
        p += key_len;
    }
    return false;
}

bool xf_handle_dz0450_setsensortime(const char *cmd_str,
                                    xf_sensor_time_cfg_t *cfg_inout,
                                    char *resp_buf,
                                    size_t resp_buf_size) {
    if (cmd_str == NULL || cfg_inout == NULL || resp_buf == NULL || resp_buf_size < 48U) {
        return false;
    }

    char cmd_name[24] = {0};
    char msgid[24]    = "0";
    (void)extract_kv_param(cmd_str, "msgid", msgid, sizeof(msgid));

    if (!extract_kv_param(cmd_str, "cmd", cmd_name, sizeof(cmd_name)) ||
        strcmp(cmd_name, "setsensortime") != 0) {
        (void)snprintf(resp_buf, resp_buf_size, "$cmd=setsensortime&result=fail&msgid=%s;", msgid);
        return false;
    }

    char sensor_id[24] = {0};
    char s_sample[16]  = {0};
    char s_upload[16]  = {0};
    char s_plus[16]    = {0};

    if (!extract_kv_param(cmd_str, "sensor_id", sensor_id, sizeof(sensor_id)) ||
        !extract_kv_param(cmd_str, "sample_intv", s_sample, sizeof(s_sample)) ||
        !extract_kv_param(cmd_str, "upload_intv", s_upload, sizeof(s_upload)) ||
        !extract_kv_param(cmd_str, "plus_intv", s_plus, sizeof(s_plus))) {
        (void)snprintf(resp_buf, resp_buf_size, "$cmd=setsensortime&result=fail&msgid=%s;", msgid);
        return false;
    }

    uint32_t sample_v = (uint32_t)strtoul(s_sample, NULL, 10);
    uint32_t upload_v = (uint32_t)strtoul(s_upload, NULL, 10);
    uint32_t plus_v   = (uint32_t)strtoul(s_plus, NULL, 10);

    if (sample_v < 1U || sample_v > 86400U || upload_v < 1U || upload_v > 259200U || plus_v < 1U || plus_v > 3600U) {
        (void)snprintf(resp_buf, resp_buf_size, "$cmd=setsensortime&result=fail&msgid=%s;", msgid);
        return false;
    }

    strncpy(cfg_inout->sensor_id, sensor_id, sizeof(cfg_inout->sensor_id) - 1U);
    cfg_inout->sensor_id[sizeof(cfg_inout->sensor_id) - 1U] = '\0';
    cfg_inout->sample_intv_s = sample_v;
    cfg_inout->upload_intv_s = upload_v;
    cfg_inout->plus_intv_s   = plus_v;

    (void)snprintf(resp_buf, resp_buf_size, "$cmd=setsensortime&result=succ&msgid=%s;", msgid);
    return true;
}

/* Lightweight zero-heap JSON field helper for Cloud Application-Layer ACK */
static bool json_extract_uint32(const char *json, const char *key, uint32_t *out_val) {
    char pat[32];
    (void)snprintf(pat, sizeof(pat), "\"%s\"", key);
    const char *p = strstr(json, pat);
    if (p == NULL) {
        return false;
    }
    p = strchr(p + strlen(pat), ':');
    if (p == NULL) {
        return false;
    }
    ++p;
    while (*p == ' ' || *p == '\t' || *p == '"') {
        ++p;
    }
    if (*p < '0' || *p > '9') {
        return false;
    }
    *out_val = (uint32_t)strtoul(p, NULL, 10);
    return true;
}

bool xf_parse_cloud_ack_json(const char *json_str, xf_cloud_ack_t *out_ack) {
    if (json_str == NULL || out_ack == NULL) {
        return false;
    }
    memset(out_ack, 0, sizeof(xf_cloud_ack_t));

    if (strstr(json_str, "\"cloud_ack\"") == NULL) {
        return false;
    }
    uint32_t msg_id = 0U;
    if (!json_extract_uint32(json_str, "msg_id", &msg_id) || msg_id == 0U) {
        return false;
    }
    out_ack->acked_msg_id = msg_id;
    out_ack->status_ok    = (strstr(json_str, "\"status\":\"ok\"") != NULL ||
                             strstr(json_str, "\"status\": \"ok\"") != NULL);
    (void)json_extract_uint32(json_str, "server_epoch", &out_ack->server_epoch_s);
    return true;
}
