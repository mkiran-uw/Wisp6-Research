#include <msp430.h>
#include "wisp-base.h"
#include "Camera/HM.h"
#include "camera_protocol.h"

WISP_dataStructInterface_t wispData;

#pragma DATA_SECTION(image, ".camera_frame")
uint8_t image[CAMERA_IMAGE_SIZE];

/* 1 = capture a test pattern at power-up, before RFID starts, and blink the result
 * (20 = OK, 2 = failed). Handy on MSP-FET power. On harvested RF power it can drain
 * the storage capacitor before RFID ever runs, so the tag never answers: keep it 0
 * there and trigger captures with a command (0x81tt) instead. */
#ifndef CAMERA_BOOT_CAPTURE
#define CAMERA_BOOT_CAPTURE 1
#endif

/* In FRAM (.TI.persistent): initialised when flashed, then kept across power loss. */
#pragma PERSISTENT(session)
static camera_session_t session = {CAMERA_IDLE};
static volatile uint8_t command_pending;
static volatile uint8_t command_bank;
static volatile uint8_t command_address;
static volatile uint16_t command_value;
static uint16_t block_write_buffer[6];

/* A requested capture normally runs at the next power-up (see camera_session_boot). If the
 * tag doesn't restart (steady supply, e.g. the MSP-FET), force a software reset (BOR) after
 * this many RFID commands, so the capture still runs from a clean power-up state.
 * (Captures run from inside the RFID loop got NACKed on RF power, captures at boot didn't.) */
#define CAMERA_PENDING_POLLS 100U

static void run_capture(void)
{
    camera_error_t error = camera_capture(image,
        (uint8_t)((session.capture_command & CAMERA_TEST_PATTERN) != 0),
        (session.capture_command & CAMERA_LONG_CAPTURE) ? CAMERA_LONG_CAPTURE_MS : CAPTURE_TIMEOUT_MS,
        &session.diag);
    camera_complete(&session, error, image);
}

#if CAMERA_BOOT_CAPTURE
static void blink_capture_status(uint8_t count)
{
    uint8_t blink;

    PDIR_LED |= PIN_LED;
    for (blink = 0; blink < count; blink++)
    {
        PLEDOUT |= PIN_LED;
        __delay_cycles(1600000U);
        PLEDOUT &= ~PIN_LED;
        __delay_cycles(1600000U);
    }
}
#endif

static void write_callback(void)
{
    command_bank = RWData.memBank;
    command_address = RWData.wordPtr;
    command_value = RWData.wrData;
    command_pending = 1;
}

void main(void)
{
    uint16_t command;
    uint8_t run_now;
    uint16_t pending_polls = 0;
#if CAMERA_BOOT_CAPTURE
    camera_error_t error;
#endif

    WISP_init();
    P4DIR |= BIT3;
    P4OUT |= BIT3;
    RWData.bwrBufPtr = block_write_buffer;
    WISP_getDataBuffers(&wispData);
    WISP_registerCallback_WRITE(&write_callback);
    WISP_setMode(MODE_READ | MODE_WRITE | MODE_USES_SEL);
    /* Do not abort on ACK: re-entering WISP_doRFID (CRC + RX setup) takes longer
     * than the reader's ACK->Req_RN gap, so every Read/Write access was missed. */
    WISP_setAbortConditions(CMD_ID_READ | CMD_ID_WRITE);

    run_now = camera_session_boot(&session);
    wispData.epcBuf[0] = CAMERA_TAG_ID;
    wispData.epcBuf[1] = CAMERA_PROTOCOL;
    wispData.epcBuf[9] = 0x60;
    wispData.epcBuf[10] = *((uint8_t *)INFO_WISP_TAGID + 1);
    wispData.epcBuf[11] = *((uint8_t *)INFO_WISP_TAGID);
    P3OUT &= ~BIT3;
    P3DIR |= BIT3;
    if (run_now)
        run_capture(); /* pending capture: the storage capacitor has just filled */

#if CAMERA_BOOT_CAPTURE
    command = CAMERA_CAPTURE_CMD | CAMERA_TEST_PATTERN;
    /* Skip it when a requested capture just ran (run_now), or it would overwrite that result. */
    if (!run_now && camera_command(&session, command))
    {
        error = camera_capture(image, (uint8_t)((command & CAMERA_TEST_PATTERN) != 0), CAPTURE_TIMEOUT_MS,
                               &session.diag);
        camera_complete(&session, error, image);
        if (error == CAMERA_OK)
            blink_capture_status(20);
        else
            blink_capture_status(2);
    }
#endif
    camera_window(&session, image, wispData.readBufPtr);

    while (FOREVER)
    {
        WISP_doRFID();
        if (session.state == CAMERA_BUSY && ++pending_polls >= CAMERA_PENDING_POLLS)
        {
            __disable_interrupt();
            PMMCTL0 = PMMPW | PMMSWBOR; /* reboot: camera_session_boot() runs the capture */
        }
        if (command_pending)
        {
            __disable_interrupt();
            command = command_value;
            command_pending = 0;
            if (command_bank != 3 || command_address != 0)
            {
                session.state = CAMERA_ERROR;
                session.error = CAMERA_BAD_BANK;
                session.selected_chunk = CAMERA_STATUS_CHUNK;
            }
            else if (camera_command(&session, command))
                pending_polls = 0; /* capture runs at the next power-up (or after the poll limit) */
            camera_window(&session, image, wispData.readBufPtr);
        }
    }
}
