/* hle_audio.c — capture guest-submitted PCM into a host ring. */
#include "hle_audio.h"

#define AUD_CAP 262144
static int16_t g_ring[AUD_CAP];
static int g_n = 0;

int     hle_audio_count(void){ return g_n; }
int16_t hle_audio_at(int i){ return (i >= 0 && i < g_n) ? g_ring[i] : 0; }

/* int submit_audio(const int16_t *buf, int nsamples) -> nsamples accepted */
static void h_submit(CPU *c){
    uint32_t buf = hle_arg(c, 1);
    int n = (int)hle_arg(c, 2);
    for (int i = 0; i < n && g_n < AUD_CAP; i++)
        g_ring[g_n++] = (int16_t)MR16(c, buf + (uint32_t)i * 2u);
    hle_return(c, (uint32_t)n, 2, 1);       /* stdcall(2) */
}

void hle_audio_register(void){
    hle_register("dsound.dll!submit_audio", h_submit);
}
