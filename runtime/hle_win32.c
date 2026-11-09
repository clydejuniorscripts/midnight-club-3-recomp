/* hle_win32.c — Win32 kernel32 HLE handlers over the guest memory buffer.
 * All are stdcall (callee pops args). The guest heap is a bump allocator carved
 * out of guest memory; HeapFree is a no-op (fine for bring-up). */
#include "hle_win32.h"
#include <stdio.h>
#include <string.h>

static uint32_t g_base = 0x00100000u, g_next = 0x00100000u, g_end = 0x00800000u;
static uint32_t g_tick = 0;

void hle_win32_setheap(uint32_t base, uint32_t size){ g_base = g_next = base; g_end = base + size; }

static void h_GetTickCount(CPU *c){ g_tick += 16; hle_return(c, g_tick, 0, 1); }
static void h_GetProcessHeap(CPU *c){ hle_return(c, 1u, 0, 1); }            /* fake handle */
static void h_HeapAlloc(CPU *c){
    uint32_t flags = hle_arg(c,2), size = hle_arg(c,3);
    uint32_t p = (g_next + 15u) & ~15u;
    if ((uint64_t)p + size > g_end){ hle_return(c, 0, 3, 1); return; }
    g_next = p + size;
    if (flags & 0x8u) memset(c->mem + p, 0, size);                         /* HEAP_ZERO_MEMORY */
    hle_return(c, p, 3, 1);
}
static void h_HeapFree(CPU *c){ hle_return(c, 1u, 3, 1); }                  /* no-op free */
static void h_lstrlenA(CPU *c){
    uint32_t p = hle_arg(c,1), n = 0;
    while (p && c->mem[p + n]) n++;
    hle_return(c, n, 1, 1);
}
static void h_lstrcpyA(CPU *c){
    uint32_t d = hle_arg(c,1), s = hle_arg(c,2), i = 0;
    do { c->mem[d+i] = c->mem[s+i]; } while (c->mem[s + i++]);
    hle_return(c, d, 2, 1);
}
static void h_OutputDebugStringA(CPU *c){
    uint32_t p = hle_arg(c,1);
    fprintf(stderr, "[OutputDebugString] %s\n", (char *)(c->mem + p));
    hle_return(c, 0, 1, 1);
}
static void h_ExitProcess(CPU *c){ hle_return(c, 0, 1, 1); }

void hle_win32_register(void){
    hle_register("KERNEL32.dll!GetTickCount",       h_GetTickCount);
    hle_register("KERNEL32.dll!GetProcessHeap",     h_GetProcessHeap);
    hle_register("KERNEL32.dll!HeapAlloc",          h_HeapAlloc);
    hle_register("KERNEL32.dll!HeapFree",           h_HeapFree);
    hle_register("KERNEL32.dll!lstrlenA",           h_lstrlenA);
    hle_register("KERNEL32.dll!lstrcpyA",           h_lstrcpyA);
    hle_register("KERNEL32.dll!OutputDebugStringA", h_OutputDebugStringA);
    hle_register("KERNEL32.dll!ExitProcess",        h_ExitProcess);
}
