#ifndef CAMERA_PROTOCOL_H_
#define CAMERA_PROTOCOL_H_

#include <stdint.h>
#include "cam.h"

typedef enum {
    CAMERA_IDLE = 0,
    CAMERA_BUSY = 1,
    CAMERA_READY = 2,
    CAMERA_ERROR = 3
} camera_state_t;

typedef enum {
    CAMERA_OK = 0,
    CAMERA_I2C_NACK = 1,
    CAMERA_I2C_TIMEOUT = 2,
    CAMERA_I2C_ARBITRATION = 3,
    CAMERA_WRONG_ID = 4,
    CAMERA_FRAME_TIMEOUT = 5,
    CAMERA_BAD_COMMAND = 6,
    CAMERA_NO_FRAME = 7,
    CAMERA_BAD_BANK = 8,
    CAMERA_POWER_LOST = 9   /* the tag restarted while a capture was running */
} camera_error_t;

/* Capture diagnostics, reported in status-window bytes 20..30 (see camera_window). */
typedef struct {
    uint8_t flags;              /* bit0 PORT3 (FVLD falling edge) ISR ran, bit1 SDA idle high,
                                   bit2 SCL idle high (sampled before the first I2C transfer) */
    uint8_t pins_seen;          /* bit0/1 FVLD P3.6 hi/lo, bit2/3 PCLK P1.5 hi/lo,
                                   bit4/5 P2.0 hi/lo, bit6/7 P2.1 hi/lo */
    uint16_t fvld_edges;        /* FVLD level changes seen by polling during the wait */
    uint16_t dma_remaining;     /* DMA0SZ when the wait ended (CAMERA_IMAGE_SIZE = no bytes) */
    uint8_t frame_count_before; /* HM01B0 REG_FRAME_COUNT before streaming */
    uint8_t frame_count_after;  /* ... after the wait (0xEE = not read / read failed). After an
                                   interrupted capture: the MCU reset cause (SYSRSTIV value) */
    uint8_t mode_select;        /* REG_MODE_SELECT read back after enabling streaming */
    uint8_t uca0_stat;          /* UCA0STATW low byte at the end (bit5 = UCOE overrun) */
    uint8_t lvld_max;           /* highest ADC sample of camera LVLD on P3.2, in 1/256 of
                                   AVCC (0xEE = not sampled) */
    uint8_t i2c_attempts;       /* tries needed for the camera's first I2C write (max 10) */
} camera_diag_t;

typedef struct {
    camera_state_t state;
    camera_error_t error;
    uint16_t frame_id;
    uint16_t checksum;
    uint16_t capture_command;
    uint16_t selected_chunk;
    uint8_t has_request;
    uint8_t has_frame;
    camera_diag_t diag;
    uint16_t boot_count;        /* power-ups since flashing (status-window byte 31, low byte) */
    uint8_t capture_tries;      /* capture attempts for the pending request */
    uint16_t magic;             /* CAMERA_SESSION_MAGIC once initialised */
} camera_session_t;

/* The session lives in FRAM and survives power loss (battery-free operation restarts the
 * MCU whenever the storage capacitor runs low). The magic includes the struct size so a
 * firmware with a different layout starts fresh. */
#define CAMERA_SESSION_MAGIC (0xC500U + (uint16_t)sizeof(camera_session_t))

/* On harvested power the storage capacitor is only guaranteed full right at power-up, so a
 * requested capture runs at the next boot; power loss mid-capture retries up to this many
 * boots before reporting CAMERA_POWER_LOST. */
#define CAMERA_CAPTURE_TRIES 3U

void camera_session_init(camera_session_t *session);
uint8_t camera_session_boot(camera_session_t *session);  /* 1 = run the pending capture now */
uint8_t camera_command(camera_session_t *session, uint16_t command);
void camera_complete(camera_session_t *session, camera_error_t error, const uint8_t *image);
void camera_window(const camera_session_t *session, const uint8_t *image, uint8_t *window);
uint16_t camera_crc16(const uint8_t *data, uint16_t size);

#endif
