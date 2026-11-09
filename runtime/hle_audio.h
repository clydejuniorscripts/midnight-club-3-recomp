/* hle_audio.h — audio output HLE. The guest submits PCM sample blocks (as a
 * DirectSound/XAudio buffer would); the handler copies them into a host ring the
 * front end drains to the real output device (Web Audio AudioWorklet on the web,
 * CoreAudio/WASAPI natively). This mirrors the real submit path. */
#ifndef RECOMP_HLE_AUDIO_H
#define RECOMP_HLE_AUDIO_H
#include "hle.h"
void    hle_audio_register(void);
int     hle_audio_count(void);     /* samples captured so far (for front end / tests) */
int16_t hle_audio_at(int i);
#endif
