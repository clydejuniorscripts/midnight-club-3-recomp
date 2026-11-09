/* interp.h — tiny x86-32 fallback interpreter for self-modifying / runtime-
 * generated code (the genexec problem). Static recompilation can't lift code
 * that doesn't exist at translate time; when dispatch_indirect lands on an
 * address with no lifted function, run the guest bytes here instead.
 *
 * Covers a core subset (mov/add/sub/and/or/xor/cmp/push/pop/call/ret/jmp/lea/
 * inc/dec, reg + [reg+disp] forms). Enough for the little thunks games JIT at
 * run time; extend as needed. Returns when the top-level call's ret executes.
 */
#ifndef RECOMP_INTERP_H
#define RECOMP_INTERP_H
#include "cpu.h"
void interp_run(CPU *c, uint32_t addr);   /* execute guest code at addr until ret */
#endif
