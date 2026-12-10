#include <msp430.h>
#include "camera_protocol.h"
#include <string.h>

static void put_word(uint8_t *data, uint16_t value)
{
    data[0] = (uint8_t)(value >> 8);
    data[1] = (uint8_t)value;
}

uint16_t camera_crc16(const uint8_t *data, uint16_t size)
{
    uint16_t crc = 0xFFFFU;
    uint8_t bit;
    while (size--)
    {
        crc ^= (uint16_t)(*data++) << 8;
        for (bit = 0; bit < 8; bit++)
            crc = (uint16_t)((crc << 1) ^ ((crc & 0x8000U) ? 0x1021U : 0U));
    }
    return crc;
}

void camera_session_init(camera_session_t *session)
{
    memset(session, 0, sizeof(*session));
    session->selected_chunk = CAMERA_STATUS_CHUNK;
    session->magic = CAMERA_SESSION_MAGIC;
}

/* Called at every power-up: start fresh after flashing, otherwise keep the last result
 * (and the frame in FRAM). A capture still marked BUSY is pending (requested, or cut off
 * by power loss): run it now while the storage capacitor is full, up to
 * CAMERA_CAPTURE_TRIES times, then give up with CAMERA_POWER_LOST. */
uint8_t camera_session_boot(camera_session_t *session)
{
    uint8_t run_capture = 0;
    uint16_t reset_cause = 0, v;
    /* SYSRSTIV lists every pending reset cause, highest priority first; reading pops one. */
    while ((v = SYSRSTIV) != 0)
        if (reset_cause == 0)
            reset_cause = v;
    if (session->magic != CAMERA_SESSION_MAGIC)
        camera_session_init(session);
    else if (session->state == CAMERA_BUSY)
    {
        /* A capture was interrupted: record why the MCU reset (status byte 27, which
         * otherwise holds frame_count_after, only set on a frame timeout). */
        session->diag.frame_count_after = (uint8_t)reset_cause;
        if (session->capture_tries < CAMERA_CAPTURE_TRIES)
        {
            session->capture_tries++;
            run_capture = 1;
        }
        else
        {
            session->state = CAMERA_ERROR;
            session->error = CAMERA_POWER_LOST;
            session->has_frame = 0;
        }
    }
    session->selected_chunk = CAMERA_STATUS_CHUNK;
    session->boot_count++;
    return run_capture;
}

uint8_t camera_command(camera_session_t *session, uint16_t command)
{
    session->selected_chunk = CAMERA_STATUS_CHUNK;
    if ((command & 0xFC00U) == CAMERA_CAPTURE_CMD)
    {
        if (session->has_request && command == session->capture_command)
            return 0;
        session->capture_command = command;
        session->has_request = 1;
        session->has_frame = 0;
        session->state = CAMERA_BUSY;
        session->error = CAMERA_OK;
        session->capture_tries = 0;
        return 1;
    }
    if (command == CAMERA_STATUS_CMD)
        return 0;
    if (command < CAMERA_CHUNK_COUNT && session->has_frame)
    {
        session->selected_chunk = command;
        session->state = CAMERA_READY;
        session->error = CAMERA_OK;
        return 0;
    }
    session->state = CAMERA_ERROR;
    session->error = command < CAMERA_CHUNK_COUNT ? CAMERA_NO_FRAME : CAMERA_BAD_COMMAND;
    return 0;
}

void camera_complete(camera_session_t *session, camera_error_t error, const uint8_t *image)
{
    session->error = error;
    session->selected_chunk = CAMERA_STATUS_CHUNK;
    session->has_frame = error == CAMERA_OK;
    session->state = error == CAMERA_OK ? CAMERA_READY : CAMERA_ERROR;
    if (error == CAMERA_OK)
    {
        session->frame_id++;
        session->checksum = camera_crc16(image, CAMERA_IMAGE_SIZE);
    }
}

void camera_window(const camera_session_t *session, const uint8_t *image, uint8_t *window)
{
    uint16_t offset;
    uint16_t count;
    memset(window, 0, CAMERA_WINDOW_SIZE);
    window[0] = CAMERA_TAG_ID;
    window[1] = CAMERA_PROTOCOL;
    window[2] = (uint8_t)session->state;
    window[3] = (uint8_t)session->error;
    put_word(window + 4, session->frame_id);
    put_word(window + 6, session->selected_chunk);
    put_word(window + 8, CAMERA_IMAGE_SIZE);
    window[11] = (uint8_t)session->capture_command;
    if (session->selected_chunk == CAMERA_STATUS_CHUNK)
    {
        window[10] = 8;
        put_word(window + 12, CAMERA_COLUMNS);
        put_word(window + 14, CAMERA_ROWS);
        put_word(window + 16, session->has_frame ? session->checksum : 0);
        window[18] = CAMERA_CHUNK_SIZE;
        window[19] = (uint8_t)((session->capture_command & CAMERA_TEST_PATTERN) != 0);
        window[20] = (uint8_t)(session->diag.flags | (session->diag.i2c_attempts << 4));
        window[21] = session->diag.pins_seen;
        put_word(window + 22, session->diag.fvld_edges);
        put_word(window + 24, session->diag.dma_remaining);
        window[26] = session->diag.frame_count_before;
        window[27] = session->diag.frame_count_after;
        window[28] = session->diag.mode_select;
        window[29] = session->diag.uca0_stat;
        window[30] = session->diag.lvld_max;
        window[31] = (uint8_t)session->boot_count;
    }
    else if (session->state == CAMERA_READY && session->has_frame)
    {
        offset = session->selected_chunk * CAMERA_CHUNK_SIZE;
        count = CAMERA_IMAGE_SIZE - offset;
        if (count > CAMERA_CHUNK_SIZE)
            count = CAMERA_CHUNK_SIZE;
        window[10] = (uint8_t)count;
        memcpy(window + CAMERA_HEADER_SIZE, image + offset, count);
    }
}
