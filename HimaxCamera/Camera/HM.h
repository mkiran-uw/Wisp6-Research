#ifndef CAMERA_HM_H_
#define CAMERA_HM_H_

#include "../camera_protocol.h"

/* ~100 frames/s measured, so 300 ms is ~30 frames: plenty for one FVLD edge plus a
 * frame, while a failed capture burns little of the harvested energy. */
#ifndef CAPTURE_TIMEOUT_MS
#define CAPTURE_TIMEOUT_MS 300U
#endif

camera_error_t camera_capture(uint8_t *image, uint8_t test_pattern, uint16_t timeout_ms,
                              camera_diag_t *diag);

#endif
