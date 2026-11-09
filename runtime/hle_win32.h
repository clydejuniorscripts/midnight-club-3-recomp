/* hle_win32.h — a starter set of Win32 (kernel32) HLE handlers + a guest heap.
 * This is the kind of library you grow per game: register what the title imports,
 * stub-and-log the rest. For the Xbox track you'd write the analogous kernel
 * ordinals (Ex, Ke, Mm, Nt families) the same way. */
#ifndef RECOMP_HLE_WIN32_H
#define RECOMP_HLE_WIN32_H
#include "hle.h"
void hle_win32_register(void);                         /* register all handlers */
void hle_win32_setheap(uint32_t base, uint32_t size);  /* guest heap region (bump allocator) */
#endif
