/* Harness: run the lifted guest function natively and check the result.
 *
 * Build (any C compiler), from this folder:
 *     clang -I../../runtime main.c sub_00401000.c ../../runtime/stubs.c -o demo
 *     gcc   -I../../runtime main.c sub_00401000.c ../../runtime/stubs.c -o demo
 * Then:  ./demo      ->  expects "eax = 55  OK"
 *
 * This is the whole point of static recompilation: the guest's x86 loop is now
 * native C running at native speed, with no emulator and no fetch/decode loop.
 */
#include "cpu.h"
#include <stdio.h>

void sub_00401000(CPU *c);   /* the lifted guest function */

int main(void) {
    CPU cpu = {0};
    sub_00401000(&cpu);
    printf("eax = %u  %s\n", cpu.eax, cpu.eax == 55 ? "OK" : "WRONG");
    return cpu.eax == 55 ? 0 : 1;
}
