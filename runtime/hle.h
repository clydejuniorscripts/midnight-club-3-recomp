/* hle.h — High-Level Emulation registry for imported (DLL/kernel) functions.
 *
 * When pelift sees `call [IAT_slot]`, it emits  hle_call(c, "DLL!func");  instead
 * of a dead-end dispatch_indirect. At startup your runtime registers a native
 * handler per import it cares about; unregistered imports are logged and stubbed
 * (eax=0), so a game boots far enough to show you the NEXT thing it needs.
 *
 * Calling convention: on entry, the return address is on the guest stack (the
 * lifter PUSH32'd it), so arguments are at [esp+4], [esp+8], ... Each handler is
 * responsible for its OWN stack cleanup, exactly like the real imported function:
 *   - cdecl  : pop the return address only            (c->esp += 4)
 *   - stdcall: pop the return address AND the args    (c->esp += 4 + argbytes)
 * Helpers below make that explicit.
 */
#ifndef RECOMP_HLE_H
#define RECOMP_HLE_H
#include "cpu.h"

typedef void (*hle_fn)(CPU *);
void hle_register(const char *name, hle_fn fn);   /* name = "DLL!func" (case-sensitive) */
/* hle_call is declared in cpu.h so generated code can call it without this header. */

/* read the Nth 32-bit stack argument (N starts at 1), given ret addr at [esp] */
static inline uint32_t hle_arg(CPU *c, int n){ return MR32(c, c->esp + 4u*n); }
/* return `val` in eax and clean up the frame: argc args, cdecl (false) or stdcall (true) */
static inline void hle_return(CPU *c, uint32_t val, int argc, int stdcall){
    c->eax = val;
    c->esp += 4u + (stdcall ? 4u*argc : 0u);
}
#endif
