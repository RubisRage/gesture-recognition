/* recorder_fw.c - PYNQ-Z2 raw IMU recorder firmware (PS side), substep 1.2.1.
 *
 * Purpose: record raw 6-axis IMU samples (gyro + accel counts, 104 Hz) from
 * the LSM6DSO on Pmod B and stream them to a host over UART0, so additional
 * recording sessions can be collected with this project's own board. It is a
 * standalone utility, NOT part of the final gesture-recognition firmware: it
 * reuses only the IMU acquisition path of the legacy first-attempt bitstream
 * (imu_controller -> spi_master -> imu_data_writer -> BRAM, handshake through
 * axi_gpio_0) and ignores the filter/inference cores in that bitstream.
 *
 * Wire protocol: recording/firmware/protocol.h (921600 baud, 8N1).
 * Flow: host sends CMD_REC_START{duration_ms}; the firmware acknowledges,
 * schedules one IMU poll every 104 Hz tick, sends one CMD_SAMPLE per captured
 * sample (raw counts + tick index + PS timestamp), announces lost ticks with
 * CMD_DROP, and ends with CMD_REC_SUMMARY (accounting counters). The host can
 * stop early with CMD_REC_STOP.
 *
 * Hardware interface (fixed PL address map of recording/hw/design_1_wrapper.xsa,
 * identical to the first attempt's design_1):
 *   axi_bram_ctrl_0  0x40000000  imu_data_writer sample words (w0..w2)
 *   axi_gpio_0       0x41200000  w = start_poll, r bit0 = poll_done
 *   PS UART0         0xE0000000  921600 baud
 * Sample configuration (imu_controller generics in the bitstream):
 *   accel +-4 g  (8192 counts/g), gyro +-500 dps (0.0175 dps/count), 104 Hz ODR.
 */
#include <stdint.h>
#include <string.h>

#include "xparameters.h"
#include "xil_types.h"
#include "xil_io.h"
#include "xuartps.h"
#include "xiltimer.h"

#include "protocol.h"

/* ------------------------------------------------------------ platform */
#ifdef XPAR_AXI_BRAM_CTRL_0_BASEADDR
#define BRAM_BASE ((uint32_t)XPAR_AXI_BRAM_CTRL_0_BASEADDR)
#else
#define BRAM_BASE 0x40000000u
#endif
#ifdef XPAR_AXI_GPIO_0_BASEADDR
#define GPIO_BASE ((uint32_t)XPAR_AXI_GPIO_0_BASEADDR)
#else
#define GPIO_BASE 0x41200000u
#endif
#ifndef XPAR_XUARTPS_0_BASEADDR
#define XPAR_XUARTPS_0_BASEADDR 0xE0000000u
#endif

#ifndef UART_BAUD
#define UART_BAUD 921600u
#endif

#define GTIMER_CTRL     0xF8F00208u   /* PS global timer control (enable bit 0) */
#define RX_BUF_CAP      64u           /* largest request payload we accept */

/* --------------------------------------------------------------- state */
static XUartPs  uart_inst;
static uint32_t uart_base = 0u;
static uint8_t  rx_buf[RX_BUF_CAP];

/* --------------------------------------------------------------- UART */
static void uart_init(void) {
    XUartPs_Config *cfg = XUartPs_LookupConfig((UINTPTR)XPAR_XUARTPS_0_BASEADDR);
    if (cfg == NULL) {
        for (;;) { }
    }
    (void)XUartPs_CfgInitialize(&uart_inst, cfg, cfg->BaseAddress);
    XUartPs_SetOperMode(&uart_inst, XUARTPS_OPER_MODE_NORMAL);
    (void)XUartPs_SetBaudRate(&uart_inst, UART_BAUD);
    uart_base = (uint32_t)cfg->BaseAddress;
}

static inline void uart_putc(uint8_t c) { XUartPs_SendByte(uart_base, (u8)c); }
static inline uint8_t uart_getc(void) { return (uint8_t)XUartPs_RecvByte(uart_base); }
static inline int uart_rx_ready(void) { return XUartPs_IsReceiveData(uart_base) ? 1 : 0; }
static inline uint8_t uart_getc_nb(void) {
    return (uint8_t)(Xil_In32(uart_base + XUARTPS_FIFO_OFFSET) & 0xFFu);
}
static void uart_put(const uint8_t *p, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) uart_putc(p[i]);
}

/* ------------------------------------------------------------- timing */
static inline uint64_t now_ticks(void) {
    XTime t;
    XTime_GetTime(&t);
    return (uint64_t)t;
}
/* Keep COUNTS_PER_SECOND inside its own parentheses: the BSP macro expands
 * to XPAR_CPU_CORE_CLOCK_FREQ_HZ/2 without parentheses. */
static inline uint64_t ticks_per_s(void) { return (uint64_t)(COUNTS_PER_SECOND); }
static inline uint32_t ticks_to_us(uint64_t dt) {
    return (uint32_t)((dt * 1000000ULL) / ticks_per_s());
}
static inline uint32_t ticks_to_ms(uint64_t dt) {
    return (uint32_t)((dt * 1000ULL) / ticks_per_s());
}

/* ----------------------------------------------------- framing / CRC16 */
static inline uint16_t crc16_byte(uint16_t crc, uint8_t b) {
    crc ^= (uint16_t)((uint16_t)b << 8);
    for (int i = 0; i < 8; i++)
        crc = (crc & 0x8000u) ? (uint16_t)((crc << 1) ^ 0x1021u) : (uint16_t)(crc << 1);
    return crc;
}
static uint16_t crc16_update(uint16_t crc, const uint8_t *p, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) crc = crc16_byte(crc, p[i]);
    return crc;
}

static void send_frame(uint8_t cmd, uint8_t status, const uint8_t *payload, uint16_t len) {
    uint8_t hdr[4];
    hdr[0] = cmd;
    hdr[1] = status;
    hdr[2] = (uint8_t)(len & 0xFFu);
    hdr[3] = (uint8_t)(len >> 8);
    uint16_t crc = crc16_update(0, hdr, 4);
    if (len) crc = crc16_update(crc, payload, len);
    uart_putc(REC_MAGIC_RSP);
    uart_put(hdr, 4);
    if (len) uart_put(payload, len);
    uart_putc((uint8_t)(crc & 0xFFu));
    uart_putc((uint8_t)(crc >> 8));
}

/* --------------------------------------------------- IMU acquisition (PL) */
/* One poll of the PL IMU controller (same sequence as the first attempt's
 * working live firmware): pulse start_poll, wait for poll_done, read the 3
 * BRAM words written by imu_data_writer, reorder to [ax, ay, az, gx, gy, gz]
 * counts. Returns 0 on success, -1 on timeout.
 * BRAM word layout: w0 = gx | (gy << 16), w1 = gz | (ax << 16),
 *                   w2 = ay | (az << 16). */
static int imu_acquire(int16_t out[6], uint64_t timeout_ticks) {
    uint64_t t0 = now_ticks();
    Xil_Out32(GPIO_BASE, 1u);
    int got = 0;
    for (;;) {
        if ((Xil_In32(GPIO_BASE) & 1u) != 0u) { got = 1; break; }
        if (now_ticks() - t0 > timeout_ticks) break;
    }
    if (!got) {
        Xil_Out32(GPIO_BASE, 0u);
        return -1;
    }
    uint32_t w0 = Xil_In32(BRAM_BASE + 0u);
    uint32_t w1 = Xil_In32(BRAM_BASE + 4u);
    uint32_t w2 = Xil_In32(BRAM_BASE + 8u);
    Xil_Out32(GPIO_BASE, 0u);
    /* wait for poll_done to drop so the next start_poll is a fresh rise */
    uint64_t t1 = now_ticks();
    while ((Xil_In32(GPIO_BASE) & 1u) != 0u) {
        if (now_ticks() - t1 > timeout_ticks) break;
    }
    int16_t gx = (int16_t)(w0 & 0xFFFFu);
    int16_t gy = (int16_t)(w0 >> 16);
    int16_t gz = (int16_t)(w1 & 0xFFFFu);
    int16_t ax = (int16_t)(w1 >> 16);
    int16_t ay = (int16_t)(w2 & 0xFFFFu);
    int16_t az = (int16_t)(w2 >> 16);
    out[0] = ax; out[1] = ay; out[2] = az;
    out[3] = gx; out[4] = gy; out[5] = gz;
    return 0;
}

/* ------------------------------------------- non-blocking RX (recording) */
typedef struct {
    uint8_t  state;
    uint8_t  hdr[4];
    uint8_t  hdr_idx;
    uint16_t len;
    uint16_t pay_idx;
    uint16_t crc;
    uint8_t  crc_lo;
    uint8_t  done_cmd;
} nbrx_t;

static void nbrx_feed(nbrx_t *s, uint8_t b) {
    switch (s->state) {
    case 0:
        if (b == REC_MAGIC_REQ) { s->state = 1; s->hdr_idx = 0; }
        break;
    case 1:
        s->hdr[s->hdr_idx++] = b;
        if (s->hdr_idx == 4) {
            s->len = (uint16_t)s->hdr[2] | ((uint16_t)s->hdr[3] << 8);
            s->crc = crc16_update(0, s->hdr, 4);
            s->pay_idx = 0;
            s->state = (s->len == 0) ? 3 : 2;
        }
        break;
    case 2:
        s->crc = crc16_byte(s->crc, b);
        s->pay_idx++;
        if (s->pay_idx == s->len) s->state = 3;
        break;
    case 3:
        s->crc_lo = b;
        s->state = 4;
        break;
    case 4: {
        uint16_t rxcrc = (uint16_t)s->crc_lo | ((uint16_t)b << 8);
        if (rxcrc == s->crc) s->done_cmd = s->hdr[0];
        s->state = 0;
        break;
    }
    default:
        s->state = 0;
        break;
    }
}

/* Drains the UART RX FIFO; returns 1 if a valid CMD_REC_STOP frame was seen. */
static int rec_poll_stop(nbrx_t *s) {
    int stop = 0;
    while (uart_rx_ready()) {
        nbrx_feed(s, uart_getc_nb());
        if (s->done_cmd == CMD_REC_STOP) {
            stop = 1;
            s->done_cmd = 0;
        } else if (s->done_cmd != 0) {
            s->done_cmd = 0;   /* ignore other valid frames during capture */
        }
    }
    return stop;
}

/* ------------------------------------------------------------ capture */
static void rec_run(uint32_t duration_ms) {
    rec_summary_t sum;
    memset(&sum, 0, sizeof(sum));
    sum.duration_ms = duration_ms;
    rec_summary_t *S = &sum;

    const uint64_t cps = ticks_per_s();
    const uint64_t period = cps / (uint64_t)REC_FS;        /* 9615 us nominal */
    const uint64_t poll_timeout = cps / 500u;              /* 2 ms */
    const uint64_t start = now_ticks();
    const uint64_t duration_ticks = ((uint64_t)duration_ms * cps) / 1000ULL;
    uint64_t next_tick = start + period;

    uint32_t seq = 0;                 /* scheduled-tick index (sample seq) */
    uint64_t t_prev = 0;
    uint32_t prev_seq = 0;
    int have_prev = 0;
    uint64_t sum_period = 0;
    uint64_t sum_pairs = 0;
    uint32_t min_period = 0xFFFFFFFFu;
    uint32_t max_period = 0;
    uint64_t max_late = 0;
    int stop_host = 0;
    nbrx_t nbrx;
    memset(&nbrx, 0, sizeof(nbrx));

    for (;;) {
        int go = 0;
        int done = 0;
        while (!go) {
            if (rec_poll_stop(&nbrx)) { stop_host = 1; done = 1; break; }
            uint64_t now = now_ticks();
            if (now - start >= duration_ticks) { stop_host = 0; done = 1; break; }
            if (now >= next_tick) go = 1;
        }
        if (done) break;

        uint64_t t_iter = now_ticks();
        uint64_t lag = (t_iter > next_tick) ? (t_iter - next_tick) : 0u;
        if (lag > period / 2u) S->n_sched_late++;
        if (lag > max_late) max_late = lag;

        int16_t raw[6];
        if (imu_acquire(raw, poll_timeout) != 0) {
            /* tick lost: announce it so the host never sees a silent gap */
            S->n_poll_timeouts++;
            S->n_dropped++;
            rec_drop_t d;
            d.seq = seq;
            d.count = 1u;
            send_frame(CMD_DROP, REC_ST_OK, (const uint8_t *)&d, (uint16_t)sizeof(d));
            seq++;
        } else {
            uint64_t t_cap = now_ticks();
            rec_sample_t s;
            s.seq = seq;
            s.t_us = ticks_to_us(t_cap - start);
            s.gx = raw[3]; s.gy = raw[4]; s.gz = raw[5];
            s.ax = raw[0]; s.ay = raw[1]; s.az = raw[2];
            send_frame(CMD_SAMPLE, REC_ST_OK, (const uint8_t *)&s, (uint16_t)sizeof(s));
            if (have_prev && (prev_seq + 1u == seq)) {
                uint32_t dp = ticks_to_us(t_cap - t_prev);
                sum_period += dp;
                sum_pairs++;
                if (dp < min_period) min_period = dp;
                if (dp > max_period) max_period = dp;
            }
            t_prev = t_cap;
            prev_seq = seq;
            have_prev = 1;
            S->n_samples++;
            seq++;
        }

        uint64_t t_end = now_ticks();
        next_tick += period;
        if (t_end > next_tick) {
            S->n_overruns++;
            uint32_t skipped = 0;
            while (next_tick < t_end) {
                next_tick += period;
                skipped++;
            }
            if (skipped) {
                S->n_skipped_ticks += skipped;
                S->n_dropped += skipped;
                rec_drop_t d;
                d.seq = seq;
                d.count = skipped;
                send_frame(CMD_DROP, REC_ST_OK, (const uint8_t *)&d, (uint16_t)sizeof(d));
                seq += skipped;
            }
        }
    }

    S->stop_reason = stop_host ? 1u : 0u;
    S->n_ticks = seq;
    S->n_period_pairs = (uint32_t)sum_pairs;
    S->mean_period_us = sum_pairs ? (uint32_t)(sum_period / sum_pairs) : 0u;
    S->min_period_us = sum_pairs ? min_period : 0u;
    S->max_period_us = sum_pairs ? max_period : 0u;
    S->max_late_us = ticks_to_us(max_late);
    S->elapsed_ms = ticks_to_ms(now_ticks() - start);
    send_frame(CMD_REC_SUMMARY, REC_ST_OK, (const uint8_t *)&sum, (uint16_t)sizeof(sum));
}

/* ------------------------------------------------------------ handlers */
static void handle_ping(uint16_t len) {
    if (len != 0) { send_frame(CMD_PING, REC_ST_ERR_PARAM, NULL, 0); return; }
    rec_ping_t info;
    memset(&info, 0, sizeof(info));
    info.magic = REC_PING_MAGIC;
    info.version = REC_FW_VERSION;
    info.fs = REC_FS;
    info.n_ch = REC_N_CH;
    info.period_us = (uint16_t)(1000000u / REC_FS);
    info.build_id = REC_BUILD_ID;
    info.features = 0u;
    send_frame(CMD_PING, REC_ST_OK, (const uint8_t *)&info, (uint16_t)sizeof(info));
}

static void handle_rec_start(const uint8_t *p, uint16_t len) {
    if (len != (uint16_t)sizeof(rec_start_req_t)) {
        send_frame(CMD_REC_START, REC_ST_ERR_PARAM, NULL, 0);
        return;
    }
    uint32_t duration_ms = (uint32_t)p[0] | ((uint32_t)p[1] << 8)
                           | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
    if (duration_ms == 0u || duration_ms > REC_MAX_DURATION_MS) {
        send_frame(CMD_REC_START, REC_ST_ERR_PARAM, NULL, 0);
        return;
    }
    rec_ack_t ack;
    ack.duration_ms = duration_ms;
    ack.period_us = (uint16_t)(1000000u / REC_FS);
    ack.fs = REC_FS;
    ack.build_id = REC_BUILD_ID;
    send_frame(CMD_REC_START, REC_ST_OK, (const uint8_t *)&ack, (uint16_t)sizeof(ack));
    rec_run(duration_ms);
    /* CMD_REC_SUMMARY has been sent; return to the command loop */
}

/* ------------------------------------------------------------ main */
int main(void) {
    uart_init();
    /* make sure the PS global timer is counting (XTime_GetTime source) */
    Xil_Out32(GTIMER_CTRL, Xil_In32(GTIMER_CTRL) | 0x1u);

    for (;;) {
        uint8_t b;
        do { b = uart_getc(); } while (b != REC_MAGIC_REQ);

        uint8_t hdr[4];
        for (int i = 0; i < 4; i++) hdr[i] = uart_getc();
        uint8_t cmd = hdr[0];
        uint16_t len = (uint16_t)hdr[2] | ((uint16_t)hdr[3] << 8);
        uint16_t crc = crc16_update(0, hdr, 4);

        int overflow = (len > RX_BUF_CAP);
        uint16_t rlen = overflow ? (uint16_t)RX_BUF_CAP : len;
        for (uint16_t i = 0; i < rlen; i++) rx_buf[i] = uart_getc();
        crc = crc16_update(crc, rx_buf, rlen);
        for (uint16_t i = rlen; i < len; i++) crc = crc16_byte(crc, uart_getc());
        uint16_t rxcrc = (uint16_t)uart_getc() | ((uint16_t)uart_getc() << 8);
        if (rxcrc != crc) {
            send_frame(cmd, REC_ST_ERR_CRC, NULL, 0);
            continue;
        }
        if (overflow) {
            send_frame(cmd, REC_ST_ERR_PARAM, NULL, 0);
            continue;
        }

        switch (cmd) {
        case CMD_PING:
            handle_ping(len);
            break;
        case CMD_REC_START:
            handle_rec_start(rx_buf, len); /* sends its own ack + summary */
            break;
        case CMD_REC_STOP:
            send_frame(cmd, REC_ST_ERR_STATE, NULL, 0);
            break;
        default:
            send_frame(cmd, REC_ST_ERR_CMD, NULL, 0);
            break;
        }
    }
}
