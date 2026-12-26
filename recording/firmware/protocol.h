/* Wire protocol shared between the PYNQ-Z2 recorder firmware (recorder_fw.c)
 * and the host tools in recording/host/. All multi-byte fields are
 * little-endian; the structs are laid out with natural alignment and no
 * implicit padding (sizes are asserted in recording/host/recorder_proto.py).
 *
 * Purpose: raw IMU recording session utility (substep 1.2.1). It only uses
 * the IMU acquisition path of the legacy first-attempt bitstream; it does not
 * filter or run any model. */
#ifndef RECORDER_PROTOCOL_H
#define RECORDER_PROTOCOL_H

#include <stdint.h>

/* ---------------------------------------------------------------- framing */
/* Frame: [magic u8][cmd u8][status u8][len u16 LE][payload len bytes][crc16 u16 LE]
 * magic  : 0xA5 for host->board requests, 0x5A for board->host frames
 * status : 0 in requests; REC_ST_* in responses
 * crc16  : CRC-16/XMODEM (poly 0x1021, init 0, no reflection) over
 *          cmd, status, len_lo, len_hi and the payload bytes. */
#define REC_MAGIC_REQ        0xA5u
#define REC_MAGIC_RSP        0x5Au

#define REC_PING_MAGIC       0x31434552u /* "REC1" little-endian */
#define REC_FW_VERSION       0x0100u
#define REC_BUILD_ID         20261222u

/* ---------------------------------------------------------- status codes */
#define REC_ST_OK            0u
#define REC_ST_ERR_CRC       1u  /* CRC mismatch on request */
#define REC_ST_ERR_CMD       2u  /* unknown command */
#define REC_ST_ERR_PARAM     3u  /* bad argument / length */
#define REC_ST_ERR_STATE     4u  /* command not allowed in current state */

/* -------------------------------------------------------------- commands */
#define CMD_PING             0x01u /* request, empty payload */
#define CMD_REC_START        0x10u /* request, payload rec_start_req_t */
#define CMD_REC_STOP         0x11u /* request, empty payload (during capture) */
#define CMD_SAMPLE           0x30u /* unsolicited board->host, one per sample */
#define CMD_REC_SUMMARY      0x31u /* board->host at end of capture */
#define CMD_DROP             0x32u /* unsolicited board->host, lost ticks */

/* acquisition parameters (must match the dataset scales of docs/02) */
#define REC_FS               104u  /* nominal sample rate [Hz] */
#define REC_N_CH             6u    /* gx, gy, gz, ax, ay, az */
#define REC_MAX_DURATION_MS  600000u /* 10 minutes */

/* --------------------------------------------------------------- structs */
/* CMD_PING response (20 bytes) */
typedef struct {
    uint32_t magic;          /* 0x00 REC_PING_MAGIC */
    uint16_t version;        /* 0x04 0x0100 */
    uint16_t fs;             /* 0x06 104 */
    uint16_t n_ch;           /* 0x08 6 */
    uint16_t period_us;      /* 0x0a nominal sample period, 9615 us */
    uint32_t build_id;       /* 0x0c yyyymmdd */
    uint32_t features;       /* 0x10 reserved, 0 */
} rec_ping_t;                /* sizeof == 20 */

/* CMD_REC_START request payload (4 bytes) */
typedef struct {
    uint32_t duration_ms;    /* 1..REC_MAX_DURATION_MS */
} rec_start_req_t;           /* sizeof == 4 */

/* CMD_REC_START response (12 bytes) */
typedef struct {
    uint32_t duration_ms;    /* accepted duration */
    uint16_t period_us;      /* nominal sample period */
    uint16_t fs;             /* 104 */
    uint32_t build_id;       /* yyyymmdd */
} rec_ack_t;                 /* sizeof == 12 */

/* CMD_SAMPLE payload (20 bytes): captured raw IMU sample in counter units.
 * seq counts scheduled acquisition ticks from 0; when no tick is lost the
 * sample sequence is 0,1,2,...,N-1 contiguous. t_us is the PS acquisition
 * timestamp in microseconds since the start of the capture loop. */
typedef struct {
    uint32_t seq;            /* 0x00 tick index */
    uint32_t t_us;           /* 0x04 time since REC_START [us] */
    int16_t  gx;             /* 0x08 gyro counts (0.0175 dps/count) */
    int16_t  gy;             /* 0x0a */
    int16_t  gz;             /* 0x0c */
    int16_t  ax;             /* 0x0e accel counts (8192 counts/g) */
    int16_t  ay;             /* 0x10 */
    int16_t  az;             /* 0x12 */
} rec_sample_t;              /* sizeof == 20 */

/* CMD_DROP payload (8 bytes): ticks [seq, seq+count) produced no sample
 * (count=1: IMU poll timeout; count>1: ticks skipped after a loop overrun). */
typedef struct {
    uint32_t seq;
    uint32_t count;
} rec_drop_t;                /* sizeof == 8 */

/* CMD_REC_SUMMARY payload (64 bytes): end-of-capture accounting. Sent as the
 * response to CMD_REC_STOP when the host stops the capture, or unsolicited
 * when the requested duration elapses. */
typedef struct {
    uint32_t duration_ms;    /* 0x00 requested duration */
    uint32_t stop_reason;    /* 0x04 0 = duration elapsed, 1 = host stop */
    uint32_t n_ticks;        /* 0x08 scheduled ticks processed (= last seq + 1) */
    uint32_t n_samples;      /* 0x0c samples captured and sent */
    uint32_t n_dropped;      /* 0x10 ticks lost (= n_ticks - n_samples) */
    uint32_t n_poll_timeouts;/* 0x14 IMU poll timeouts (tick lost) */
    uint32_t n_skipped_ticks;/* 0x18 ticks skipped after loop overruns */
    uint32_t n_overruns;     /* 0x1c iterations that ended after the next tick */
    uint32_t n_sched_late;   /* 0x20 ticks started > period/2 late */
    uint32_t max_late_us;    /* 0x24 max start lateness vs scheduled tick */
    uint32_t mean_period_us; /* 0x28 mean spacing of consecutive captured ticks */
    uint32_t min_period_us;  /* 0x2c min spacing (no-drop pairs only) */
    uint32_t max_period_us;  /* 0x30 max spacing */
    uint32_t n_period_pairs; /* 0x34 number of pairs in the period statistics */
    uint32_t elapsed_ms;     /* 0x38 actual capture wall time */
    uint32_t reserved;       /* 0x3c */
} rec_summary_t;             /* sizeof == 64 */

#endif /* RECORDER_PROTOCOL_H */
