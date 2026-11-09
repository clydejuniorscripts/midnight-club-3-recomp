/* hle_input.h — XInput-style controller HLE. The host (web shell / native front
 * end) pushes the current pad state; the guest reads it through XInputGetState,
 * which writes an XINPUT_STATE into guest memory. DirectInput/XInput on Xbox 360
 * and the original Xbox controller API follow the same shape. */
#ifndef RECOMP_HLE_INPUT_H
#define RECOMP_HLE_INPUT_H
#include "hle.h"
void hle_input_register(void);
void hle_input_set_buttons(uint16_t buttons);    /* host -> guest pad buttons */
void hle_input_set_thumb(int16_t lx, int16_t ly);
#endif
