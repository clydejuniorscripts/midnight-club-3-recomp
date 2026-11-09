/* Minimal runtime stubs so lifted code links. A real build replaces these with
 * the indirect-dispatch table, a #DE handler, and an unsupported-insn logger. */
#include "cpu.h"
#include <stdio.h>
#include <stdlib.h>

void dispatch_indirect(CPU *c, uint32_t target) {
    (void)c;
    fprintf(stderr, "indirect call/jump to 0x%08x (no dispatch table)\n", target);
    exit(2);
}
void unsupported_insn(CPU *c, uint32_t addr, const char *why) {
    (void)c;
    fprintf(stderr, "unsupported instruction at 0x%08x: %s\n", addr, why);
    exit(3);
}
void divide_error(CPU *c) {
    (void)c;
    fprintf(stderr, "#DE divide error\n");
    exit(4);
}
