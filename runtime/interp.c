/* interp.c — minimal x86-32 interpreter for runtime-generated / self-modifying
 * code. Reuses the ALU/flag helpers in cpu.h so results match the lifter exactly. */
#include "interp.h"

typedef struct { int is_reg; uint32_t *rp; uint32_t ea; } Oper;

static uint32_t rd32(CPU *c, uint32_t ip){ return MR32(c, ip); }

static uint32_t rd_op(CPU *c, Oper o){ return o.is_reg ? *o.rp : MR32(c, o.ea); }
static void     wr_op(CPU *c, Oper o, uint32_t v){ if (o.is_reg) *o.rp = v; else MW32(c, o.ea, v); }

static int cond(CPU *c, int cc){
    switch (cc){
      case 0: return c->of;          case 1: return !c->of;
      case 2: return c->cf;          case 3: return !c->cf;
      case 4: return c->zf;          case 5: return !c->zf;
      case 6: return c->cf||c->zf;   case 7: return !c->cf&&!c->zf;
      case 8: return c->sf;          case 9: return !c->sf;
      case 10: return c->pf;         case 11: return !c->pf;
      case 12: return c->sf!=c->of;  case 13: return c->sf==c->of;
      case 14: return c->zf||(c->sf!=c->of); default: return !c->zf&&(c->sf==c->of);
    }
}

static uint32_t decode_modrm(CPU *c, uint32_t **R, uint32_t ip, Oper *o, int *reg){
    uint8_t m = c->mem[ip++]; int mod = m>>6, rg = (m>>3)&7, rm = m&7; *reg = rg;
    if (mod == 3){ o->is_reg = 1; o->rp = R[rm]; o->ea = 0; return ip; }
    o->is_reg = 0; o->rp = 0; uint32_t base = 0;
    if (rm == 4){                                   /* SIB */
        uint8_t sib = c->mem[ip++]; int ss = sib>>6, idx = (sib>>3)&7, bs = sib&7;
        base = (bs==5 && mod==0) ? 0 : *R[bs];
        if (idx != 4) base += (*R[idx]) << ss;
        if (bs==5 && mod==0){ base += rd32(c, ip); ip += 4; }
    } else if (rm==5 && mod==0){ base = rd32(c, ip); ip += 4; }
    else base = *R[rm];
    if (mod==1){ base += (int32_t)(int8_t)c->mem[ip++]; }
    else if (mod==2){ base += (int32_t)rd32(c, ip); ip += 4; }
    o->ea = base; return ip;
}

static void alu_imm(CPU *c, Oper *o, int sub, uint32_t imm){
    uint32_t a = rd_op(c, *o);
    switch (sub){
      case 0: wr_op(c,*o, do_add(c,a,imm,4)); break;
      case 1: wr_op(c,*o, do_logic(c, a|imm, 4)); break;
      case 2: wr_op(c,*o, do_adc(c,a,imm,4)); break;
      case 3: wr_op(c,*o, do_sbb(c,a,imm,4)); break;
      case 4: wr_op(c,*o, do_logic(c, a&imm, 4)); break;
      case 5: wr_op(c,*o, do_sub(c,a,imm,4)); break;
      case 6: wr_op(c,*o, do_logic(c, a^imm, 4)); break;
      case 7: (void)do_sub(c,a,imm,4); break;           /* cmp */
    }
}

void interp_run(CPU *c, uint32_t addr){
    uint32_t *R[8] = {&c->eax,&c->ecx,&c->edx,&c->ebx,&c->esp,&c->ebp,&c->esi,&c->edi};
    uint32_t ip = addr;
    for (long guard = 0; guard < 4000000L; guard++){
        uint8_t op = c->mem[ip++];
        if (op == 0x0F){
            uint8_t op2 = c->mem[ip++];
            if (op2 >= 0x80 && op2 <= 0x8F){ int32_t rel = (int32_t)rd32(c,ip); ip += 4;
                if (cond(c, op2 & 0xF)) ip += (uint32_t)rel; continue; }
            if (op2 == 0x1F){ Oper o; int rg; ip = decode_modrm(c,R,ip,&o,&rg); continue; } /* nop /r */
            c->eip = ip; return;                              /* unsupported 0F */
        }
        if (op >= 0xB8 && op <= 0xBF){ *R[op-0xB8] = rd32(c,ip); ip += 4; continue; }
        if (op >= 0x50 && op <= 0x57){ c->esp -= 4; MW32(c,c->esp,*R[op-0x50]); continue; }
        if (op >= 0x58 && op <= 0x5F){ *R[op-0x58] = MR32(c,c->esp); c->esp += 4; continue; }
        if (op >= 0x40 && op <= 0x47){ *R[op-0x40] = do_inc(c,*R[op-0x40],4); continue; }
        if (op >= 0x48 && op <= 0x4F){ *R[op-0x48] = do_dec(c,*R[op-0x48],4); continue; }
        if (op >= 0x70 && op <= 0x7F){ int8_t rel = (int8_t)c->mem[ip++];
            if (cond(c, op & 0xF)) ip += (uint32_t)(int32_t)rel; continue; }
        switch (op){
          case 0x90: continue;
          case 0xCC: case 0xF4: c->eip = ip; return;
          case 0xC3: c->esp += 4; c->eip = ip; return;
          case 0xC2: { uint16_t n = MR16(c,ip); ip += 2; c->esp += 4u + n; c->eip = ip; return; }
          case 0xE8: { int32_t rel = (int32_t)rd32(c,ip); ip += 4; c->esp -= 4; MW32(c,c->esp,ip); ip += (uint32_t)rel; continue; }
          case 0xE9: { int32_t rel = (int32_t)rd32(c,ip); ip += 4; ip += (uint32_t)rel; continue; }
          case 0xEB: { int8_t rel = (int8_t)c->mem[ip++]; ip += (uint32_t)(int32_t)rel; continue; }
          case 0x68: { c->esp -= 4; MW32(c,c->esp, rd32(c,ip)); ip += 4; continue; }
          case 0x6A: { int8_t v = (int8_t)c->mem[ip++]; c->esp -= 4; MW32(c,c->esp,(uint32_t)(int32_t)v); continue; }
        }
        Oper o; int reg; ip = decode_modrm(c, R, ip, &o, &reg);
        switch (op){
          case 0x88: if(o.is_reg){*o.rp=(*o.rp&0xffffff00u)|(*R[reg]&0xffu);} else MW8(c,o.ea,*R[reg]); break;
          case 0x8A: *R[reg]=(*R[reg]&0xffffff00u)|(rd_op(c,o)&0xffu); break;
          case 0x89: wr_op(c,o, *R[reg]); break;
          case 0x8B: *R[reg] = rd_op(c,o); break;
          case 0x01: wr_op(c,o, do_add(c, rd_op(c,o), *R[reg], 4)); break;
          case 0x03: *R[reg] = do_add(c, *R[reg], rd_op(c,o), 4); break;
          case 0x29: wr_op(c,o, do_sub(c, rd_op(c,o), *R[reg], 4)); break;
          case 0x2B: *R[reg] = do_sub(c, *R[reg], rd_op(c,o), 4); break;
          case 0x21: wr_op(c,o, do_logic(c, rd_op(c,o) & *R[reg], 4)); break;
          case 0x23: *R[reg] = do_logic(c, *R[reg] & rd_op(c,o), 4); break;
          case 0x09: wr_op(c,o, do_logic(c, rd_op(c,o) | *R[reg], 4)); break;
          case 0x0B: *R[reg] = do_logic(c, *R[reg] | rd_op(c,o), 4); break;
          case 0x31: wr_op(c,o, do_logic(c, rd_op(c,o) ^ *R[reg], 4)); break;
          case 0x33: *R[reg] = do_logic(c, *R[reg] ^ rd_op(c,o), 4); break;
          case 0x39: (void)do_sub(c, rd_op(c,o), *R[reg], 4); break;
          case 0x3B: (void)do_sub(c, *R[reg], rd_op(c,o), 4); break;
          case 0x85: (void)do_logic(c, rd_op(c,o) & *R[reg], 4); break;
          case 0x8D: *R[reg] = o.ea; break;                      /* lea */
          case 0xC7: { uint32_t imm = rd32(c,ip); ip += 4; wr_op(c,o,imm); break; }
          case 0x81: { uint32_t imm = rd32(c,ip); ip += 4; alu_imm(c,&o,reg,imm); break; }
          case 0x83: { int8_t imm8 = (int8_t)c->mem[ip++]; alu_imm(c,&o,reg,(uint32_t)(int32_t)imm8); break; }
          case 0xFF:
            if (reg==0) wr_op(c,o, do_inc(c, rd_op(c,o), 4));
            else if (reg==1) wr_op(c,o, do_dec(c, rd_op(c,o), 4));
            else if (reg==6){ c->esp -= 4; MW32(c,c->esp, rd_op(c,o)); }
            else if (reg==2 || reg==3){ uint32_t t = rd_op(c,o); c->esp -= 4; MW32(c,c->esp,ip); ip = t; }
            else if (reg==4 || reg==5){ ip = rd_op(c,o); }
            else { c->eip = ip; return; }
            break;
          default: c->eip = ip; return;                           /* unsupported */
        }
    }
    c->eip = ip;
}
