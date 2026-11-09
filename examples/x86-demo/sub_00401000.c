#include "cpu.h"

void sub_00401000(CPU *c);

void sub_00401000(CPU *c)
{
    goto L_00401000;
L_00401000:;
    /* 00401000  mov eax, 0 */
    c->eax = (uint32_t)(0x0u);
    /* 00401005  mov ecx, 1 */
    c->ecx = (uint32_t)(0x1u);
L_0040100a:;
    /* 0040100a  add eax, ecx */
    c->eax = (uint32_t)((c->eax) + (c->ecx));
    /* 0040100c  inc ecx */
    c->ecx = (uint32_t)((c->ecx) + 1u);
    /* 0040100d  cmp ecx, 0xa */
    do_sub(c, c->ecx, 0xau, 4);
    /* 00401010  jle 0x40100a */
    if ((c->zf||(c->sf!=c->of))) goto L_0040100a;
    /* 00401012  ret  */
    c->esp += 4u; return;
}
