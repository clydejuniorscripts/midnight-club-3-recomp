/* hle_input.c — XInputGetState writing XINPUT_STATE into guest memory. */
#include "hle_input.h"

static uint16_t g_buttons = 0;
static int16_t  g_lx = 0, g_ly = 0;
static uint32_t g_packet = 0;

void hle_input_set_buttons(uint16_t b){ g_buttons = b; g_packet++; }
void hle_input_set_thumb(int16_t lx, int16_t ly){ g_lx = lx; g_ly = ly; g_packet++; }

/* DWORD XInputGetState(DWORD dwUserIndex, XINPUT_STATE *pState) -> ERROR_SUCCESS(0)
 * XINPUT_STATE = { DWORD dwPacketNumber; XINPUT_GAMEPAD Gamepad; }
 * XINPUT_GAMEPAD = { WORD wButtons; BYTE bLT; BYTE bRT; SHORT LX,LY,RX,RY; } */
static void h_XInputGetState(CPU *c){
    uint32_t p = hle_arg(c, 2);
    if (p){
        MW32(c, p,      g_packet);
        MW16(c, p + 4,  g_buttons);
        MW8 (c, p + 6,  0);
        MW8 (c, p + 7,  0);
        MW16(c, p + 8,  (uint16_t)g_lx);
        MW16(c, p + 10, (uint16_t)g_ly);
        MW16(c, p + 12, 0);
        MW16(c, p + 14, 0);
    }
    hle_return(c, 0, 2, 1);                 /* ERROR_SUCCESS, stdcall(2) */
}

void hle_input_register(void){
    hle_register("xinput1_3.dll!XInputGetState", h_XInputGetState);
}
