/* hle.c — name-keyed dispatch for imported functions. */
#include "hle.h"
#include <string.h>
#include <stdio.h>

#define HLE_MAX 512
static struct { const char *name; hle_fn fn; } g_hle[HLE_MAX];
static int g_hle_n = 0;

void hle_register(const char *name, hle_fn fn) {
    if (g_hle_n < HLE_MAX) { g_hle[g_hle_n].name = name; g_hle[g_hle_n].fn = fn; g_hle_n++; }
}

void hle_call(CPU *c, const char *name) {
    for (int i = 0; i < g_hle_n; i++)
        if (strcmp(g_hle[i].name, name) == 0) { g_hle[i].fn(c); return; }
    /* stub-and-log: unimplemented import. Assume cdecl (pop return addr only). */
    fprintf(stderr, "[hle] unimplemented import: %s  (stubbed -> eax=0)\n", name);
    c->eax = 0;
    c->esp += 4u;
}
