/* gesture_proto.h - Phase 3 gesture system UART protocol (PS firmware <-> host).
 *
 * Framing and CRC are reused unchanged from the recorder tools:
 *   [magic u8][cmd u8][status u8][len u16 LE][payload len bytes][crc16 u16 LE]
 * Magic 0xA5 = host->board request, 0x5A = board->host frame.
 * CRC-16/XMODEM (poly 0x1021, init 0) over cmd,status,len_lo,len_hi,payload.
 * All multi-byte fields are little-endian; structs use natural alignment and
 * have no implicit padding (sizes asserted in host/gesture_proto.py).
 *
 * Variant-specific commands are compile-time selected: live-only commands are
 * rejected with ERR_CMD in replay builds and vice versa; FILTER_CTRL/DEBUG_CFG
 * and filter flag bits are rejected in raw builds.
 */
#ifndef GESTURE_PROTO_H
#define GESTURE_PROTO_H

#include <stdint.h>

/* ---------------------------------------------------------------- framing */
#define GESTURE_MAGIC_REQ           0xA5u
#define GESTURE_MAGIC_RSP           0x5Au
#define GESTURE_PING_MAGIC          0x31534547u /* "GES1" little-endian */
#define GESTURE_FW_VERSION          0x0100u
#define GESTURE_BUILD_ID            20261224u

/* status codes reused from the recorder */
#define GESTURE_ST_OK               0u
#define GESTURE_ST_ERR_CRC          1u
#define GESTURE_ST_ERR_CMD          2u
#define GESTURE_ST_ERR_PARAM        3u
#define GESTURE_ST_ERR_STATE        4u

/* commands */
#define CMD_G_PING                  0x01u
#define CMD_G_INFO                  0x02u
#define CMD_G_STATUS                0x03u
#define CMD_G_STATUS_CLEAR          0x04u
#define CMD_G_SCRATCH               0x05u
#define CMD_G_CTRL                  0x06u
#define CMD_G_DATAPATH_RESET        0x07u
#define CMD_G_RING_READ             0x10u
#define CMD_G_MAILBOX_PUSH          0x20u /* replay only */
#define CMD_G_FILTER_CTRL           0x21u /* non-raw only */
#define CMD_G_DEBUG_CFG             0x22u /* IIR only */
#define CMD_G_DIRECT_INFER          0x30u /* all variants */
#define CMD_G_START_LIVE            0x40u /* live only */
#define CMD_G_LIVE_PRED             0x41u /* unsolicited board->host */
#define CMD_G_LIVE_SUMMARY          0x42u /* board->host at end of live run */
#define CMD_G_STOP_LIVE             0x43u /* live only, during live run */
#define CMD_G_START_REPLAY          0x50u /* replay only */
#define CMD_G_STOP_REPLAY           0x51u /* replay only */

/* variant encoding: 0x4753_0000 | (source<<4) | (filter<<2) | model */
#define GESTURE_VARIANT_BASE        0x47530000u
#define GESTURE_MODEL_CNN           0u
#define GESTURE_MODEL_SNN           1u
#define GESTURE_FILTER_RAW          0u
#define GESTURE_FILTER_FIR          1u
#define GESTURE_FILTER_IIR          2u
#define GESTURE_SOURCE_LIVE         0u
#define GESTURE_SOURCE_REPLAY       1u

/* PL register map offsets from gesture_axi_ctrl base (0x43C1_0000) */
#define G_CTRL_VARIANT_ID           0x00u
#define G_CTRL_CTRL                 0x04u
#define G_CTRL_STATUS               0x08u
#define G_CTRL_STATUS_CLEAR         0x0Cu
#define G_CTRL_MBOX_W0              0x10u
#define G_CTRL_MBOX_W1              0x14u
#define G_CTRL_MBOX_W2              0x18u
#define G_CTRL_MBOX_PUSH            0x1Cu
#define G_CTRL_SRC_COUNT            0x20u
#define G_CTRL_SRC_DROP_COUNT       0x24u
#define G_CTRL_FILTER_BUSY_CYCLES   0x28u
#define G_CTRL_FILTER_LAST_LATENCY  0x2Cu
#define G_CTRL_FILTER_OUT_COUNT     0x30u
#define G_CTRL_FILTER_ERR_COUNT     0x34u
#define G_CTRL_RING0_WRITE_COUNT    0x38u
#define G_CTRL_RING1_WRITE_COUNT    0x3Cu
#define G_CTRL_RING0_WRAP_COUNT     0x40u
#define G_CTRL_RING1_WRAP_COUNT     0x44u
#define G_CTRL_DEBUG_CFG            0x48u
#define G_CTRL_SCRATCH              0x4Cu
#define G_CTRL_STATUS_WORDS         20u /* 0x00..0x4C */

/* CTRL bits */
#define G_CTRLB_SRC_EN              0x01u
#define G_CTRLB_FILTER_EN           0x02u
#define G_CTRLB_FILTER_WARM         0x04u
#define G_CTRLB_FILTER_RESET        0x08u
#define G_CTRLB_DATAPATH_RESET      0x10u
#define G_CTRLB_RING_STALL          0x20u
#define G_CTRLB_RW_MASK             0x27u /* bits 0,1,2,5 */

/* STATUS bits */
#define G_STATB_SRC_READY           0u
#define G_STATB_FILTER_BUSY         1u
#define G_STATB_FILTER_WARM_DONE    2u
#define G_STATB_FRAMING_ERR         3u
#define G_STATB_LIVE_FIFO_EMPTY     4u
#define G_STATB_LIVE_OVERFLOW       5u
#define G_STATB_LIVE_CFG_DONE       6u
#define G_STATB_LIVE_TIMEOUT        7u
#define G_STATB_RING_STALL          8u
#define G_STATB_MBOX_READY          9u
#define G_STATB_MBOX_OVERFLOW       10u
#define G_STATB_LIVE_BUSY           11u

/* window / ring geometry */
#define GESTURE_WINDOW              150u
#define GESTURE_HOP                 25u
#define GESTURE_RING_DEPTH          1024u
#define GESTURE_RING_SLOT_WORDS     4u
#define GESTURE_RING_SLOT_BYTES     16u
#define GESTURE_RING_READ_MAX       128u
#define GESTURE_MAX_PUSH_SAMPLES    128u
#define GESTURE_MAX_DIRECT_REPEATS  16u

/* model input BRAM layout: window base 0x4000_0100, 1800 bytes */
#define GESTURE_INPUT_BRAM_BASE     0x40000000u
#define GESTURE_INPUT_WIN_BASE      0x40000100u
#define GESTURE_INPUT_WIN_BYTES     1800u
#define GESTURE_INPUT_WIN_WORDS     450u
#define GESTURE_GUARD_WORDS         64u

/* timing indices in gesture_result_t::timing[8] */
#define GESTURE_T_UART_RX           0u
#define GESTURE_T_RING_READ         1u
#define GESTURE_T_WIN_PREP          2u
#define GESTURE_T_INPUT_WRITE       3u
#define GESTURE_T_CORE_EXEC         4u
#define GESTURE_T_RESULT_READ       5u
#define GESTURE_T_UART_TX           6u
#define GESTURE_T_TOTAL             7u
#define GESTURE_TIMING_WORDS        8u

/* result flags */
#define GRES_FLAG_GUARD_BEFORE      0x01u
#define GRES_FLAG_GUARD_AFTER       0x02u
#define GRES_FLAG_WINDOW_MODIFIED   0x04u
#define GRES_FLAG_CORE_TIMEOUT      0x08u
#define GRES_FLAG_PRED_VLD_MISSING  0x10u

/* summary stop reasons */
#define GESTURE_STOP_DURATION       0u
#define GESTURE_STOP_MAX_WINDOWS    1u
#define GESTURE_STOP_HOST           2u

/* live start flags */
#define GESTURE_LIVE_FLAG_INCLUDE_WIN 0x01u
#define GESTURE_LIVE_FLAG_WARM        0x02u
#define GESTURE_LIVE_FLAG_FILTER_EN   0x04u

/* replay start flags */
#define GESTURE_REPLAY_FLAG_WARM      0x01u
#define GESTURE_REPLAY_FLAG_FILTER_EN 0x02u

/* --------------------------------------------------------------- structs */
/* CMD_G_PING response (20 bytes), same shape as rec_ping_t */
typedef struct {
    uint32_t magic;
    uint16_t version;
    uint16_t fs;
    uint16_t n_ch;
    uint16_t period_us;
    uint32_t build_id;
    uint32_t features;
} gesture_ping_t;                 /* 20 */

/* CMD_G_INFO response (80 bytes) */
typedef struct {
    uint32_t variant_id;
    uint32_t model;
    uint32_t filter;
    uint32_t source;
    uint32_t window;
    uint32_t hop;
    uint32_t input_f;
    uint32_t has_ring1;
    uint32_t has_filter;
    uint32_t has_live;
    uint32_t fw_version;
    uint32_t reserved;
    char     project[32];
} gesture_info_rsp_t;             /* 80 */

/* generic read/write register response (8 bytes) */
typedef struct {
    uint32_t value;
    uint32_t status;
} reg_rw_rsp_t;                   /* 8 */

/* inference result returned for one window (184 bytes) */
typedef struct {
    uint32_t variant_id;
    uint32_t model;
    int32_t  pred;
    int32_t  logits[5];
    int32_t  activity[4];
    uint16_t enc[50];
    uint32_t timing[8];
    uint32_t flags;
} gesture_result_t;               /* 184 */

/* START_LIVE / START_REPLAY acknowledgement (32 bytes) */
typedef struct {
    uint32_t variant_id;
    uint32_t model;
    uint32_t filter;
    uint32_t source;
    uint32_t flags;
    uint32_t window;
    uint32_t hop;
    uint32_t input_f;
} gesture_ack_t;                  /* 32 */

/* CMD_G_START_LIVE request (16 bytes) */
typedef struct {
    uint32_t duration_ms;   /* 1..600000 */
    uint32_t max_windows;   /* 0 = unlimited */
    uint32_t flags;         /* bit0 include_window, bit1 warm, bit2 filter_en */
    uint32_t reserved;      /* must be 0 */
} live_start_req_t;               /* 16 */

/* CMD_G_START_REPLAY request (16 bytes) */
typedef struct {
    uint32_t flags;         /* bit0 warm, bit1 filter_en (0 raw / 1 filtered) */
    uint32_t reserved0;
    uint32_t reserved1;
    uint32_t reserved2;
} replay_start_req_t;             /* 16 */

/* live/replay summary (96 bytes = 24 u32) */
typedef struct {
    uint32_t variant_id;
    uint32_t duration_ms;
    uint32_t elapsed_ms;
    uint32_t stop_reason;
    uint32_t n_samples_written;
    uint32_t n_samples_read;
    uint32_t n_missing;
    uint32_t n_pending_unread;
    uint32_t n_gap_events;
    uint32_t n_windows_used;
    uint32_t n_windows_rejected;
    uint32_t n_predictions;
    uint32_t ring0_wrap_count;
    uint32_t ring1_wrap_count;
    uint32_t ring1_write_count;
    uint32_t src_count;
    uint32_t src_drop_count;
    uint32_t filter_out_count;
    uint32_t filter_err_count;
    uint32_t status_final;
    uint32_t ctrl_final;
    uint32_t first_seq_read;
    uint32_t last_seq_read;
    uint32_t reserved;
} gesture_summary_t;              /* 96 */

/* CMD_G_LIVE_PRED payload prefix (216 bytes); optional int16 q[900]
 * channel-major follows when window_bytes == 1800. */
typedef struct {
    uint32_t variant_id;
    uint32_t model;
    uint32_t filter;
    uint32_t source;
    uint32_t window_index;
    uint32_t window_start_seq;
    uint32_t t_us;
    uint32_t window_bytes;
    gesture_result_t result;
} live_pred_t;                    /* 216 */

/* CMD_G_RING_READ request (12 bytes) */
typedef struct {
    uint32_t ring;          /* 0 = ring0, 1 = ring1 (live filtered only) */
    uint32_t start_seq;
    uint32_t count;         /* 1..GESTURE_RING_READ_MAX */
} ring_read_req_t;                /* 12 */

/* CMD_G_RING_READ response header (24 bytes), followed by `count`
 * ring_sample_t records. */
typedef struct {
    uint32_t ring;
    uint32_t start_seq;
    uint32_t count;
    uint32_t valid_count;   /* records whose stored seq == expected seq */
    uint32_t write_count;
    uint32_t wrap_count;
} ring_read_rsp_t;                /* 24 */

/* one ring slot as stored in BRAM (16 bytes) */
typedef struct {
    uint32_t seq;
    int16_t  ch[6];         /* gx, gy, gz, ax, ay, az */
} ring_sample_t;                  /* 16 */

/* CMD_G_DIRECT_INFER request (1804 bytes): channel-major q[900] */
typedef struct {
    uint32_t repeats;       /* 1..GESTURE_MAX_DIRECT_REPEATS */
    int16_t  win[900];      /* q_cm[c * 150 + t] */
} direct_infer_req_t;             /* 1804 */

/* MAILBOX_PUSH request payload is N * mb_sample_t (N = len/12, 1..128) */
typedef struct {
    int16_t ch[6];          /* gx, gy, gz, ax, ay, az */
} mb_sample_t;                    /* 12 */

/* MAILBOX_PUSH response header (64 bytes), followed by n_predictions
 * records, each 200-byte replay_pred_hdr_t + 1800-byte q[900]. */
typedef struct {
    uint32_t n_accepted;
    uint32_t n_predictions;
    uint32_t src_count;
    uint32_t ring0_write_count;
    uint32_t ring0_wrap_count;
    uint32_t src_drop_count;
    uint32_t filter_out_count;
    uint32_t status;
    uint32_t total_windows_used;
    uint32_t total_windows_rejected;
    uint32_t total_samples_read;
    uint32_t total_missing;
    uint32_t total_gap_events;
    uint32_t pending_unread;
    uint32_t record_bytes;  /* 2000 */
    uint32_t reserved;
} mailbox_push_rsp_t;             /* 64 */

typedef struct {
    uint32_t window_index;
    uint32_t window_start_seq;
    uint32_t t_us;
    uint32_t flags;
    gesture_result_t result;
} replay_pred_hdr_t;              /* 200 */

/* compile-time size checks (Vitis/Task 3.5 uses the same values) */
typedef char gesture_assert_ping[sizeof(gesture_ping_t) == 20 ? 1 : -1];
typedef char gesture_assert_info[sizeof(gesture_info_rsp_t) == 80 ? 1 : -1];
typedef char gesture_assert_rw[sizeof(reg_rw_rsp_t) == 8 ? 1 : -1];
typedef char gesture_assert_result[sizeof(gesture_result_t) == 184 ? 1 : -1];
typedef char gesture_assert_ack[sizeof(gesture_ack_t) == 32 ? 1 : -1];
typedef char gesture_assert_lstart[sizeof(live_start_req_t) == 16 ? 1 : -1];
typedef char gesture_assert_rstart[sizeof(replay_start_req_t) == 16 ? 1 : -1];
typedef char gesture_assert_summary[sizeof(gesture_summary_t) == 96 ? 1 : -1];
typedef char gesture_assert_lpred[sizeof(live_pred_t) == 216 ? 1 : -1];
typedef char gesture_assert_rreq[sizeof(ring_read_req_t) == 12 ? 1 : -1];
typedef char gesture_assert_rrsp[sizeof(ring_read_rsp_t) == 24 ? 1 : -1];
typedef char gesture_assert_rsamp[sizeof(ring_sample_t) == 16 ? 1 : -1];
typedef char gesture_assert_direct[sizeof(direct_infer_req_t) == 1804 ? 1 : -1];
typedef char gesture_assert_mbsamp[sizeof(mb_sample_t) == 12 ? 1 : -1];
typedef char gesture_assert_mbrsp[sizeof(mailbox_push_rsp_t) == 64 ? 1 : -1];
typedef char gesture_assert_rpred[sizeof(replay_pred_hdr_t) == 200 ? 1 : -1];

#endif /* GESTURE_PROTO_H */
