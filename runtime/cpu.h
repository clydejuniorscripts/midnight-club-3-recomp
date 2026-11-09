/* cpu.h — x86-32 runtime the lifted C links against.
 *
 * The "context struct" every recompiler has (cf. N64Recomp recomp_context,
 * XenonRecomp PPCContext, NFSU2Recomp CPU). Guest state lives here; guest memory
 * is a separate flat buffer so the compiler may assume they don't alias.
 *
 * ALU + flag semantics live in width-aware inline helpers (do_add, do_sub, ...)
 * so the generated C stays small and readable and the tricky flag math is in
 * one audited place. Widths are in BYTES (1,2,4). Still a teaching subset:
 * no x87/SSE, no segment math beyond fs/gs bases, PF computed over the low byte.
 */
#ifndef RECOMP_CPU_H
#define RECOMP_CPU_H
#include <stdint.h>
#include <string.h>
#include <math.h>

typedef struct CPU {
    uint32_t eax, ecx, edx, ebx, esp, ebp, esi, edi, eip;
    uint8_t  cf, zf, sf, of, pf, af, df;      /* separate fields => cheap liveness */
    uint32_t fs_base, gs_base;
    double   st[8]; int fpu_top;              /* x87 stack (modeled as doubles) */
    union { float f[4]; double d[2]; int32_t i32[4]; uint32_t u32[4];
            uint64_t u64[2]; uint16_t u16[8]; uint8_t u8[16]; int8_t i8[16]; } xmm[8];
    uint8_t *mem;                             /* guest memory base (NULL for pure-arith) */
} CPU;

/* ---- memory access (guest addr -> host) ---- */
#define MR8(c,ea)    (*(uint8_t  *)((c)->mem + (uint32_t)(ea)))
#define MR16(c,ea)   (*(uint16_t *)((c)->mem + (uint32_t)(ea)))
#define MR32(c,ea)   (*(uint32_t *)((c)->mem + (uint32_t)(ea)))
#define MR64(c,ea)   (*(uint64_t *)((c)->mem + (uint32_t)(ea)))
#define MW8(c,ea,v)  (MR8 (c,ea) = (uint8_t )(v))
#define MW16(c,ea,v) (MR16(c,ea) = (uint16_t)(v))
#define MW32(c,ea,v) (MR32(c,ea) = (uint32_t)(v))
#define MW64(c,ea,v) (MR64(c,ea) = (uint64_t)(v))

/* ---- stack ---- */
#define PUSH32(c,v) do { (c)->esp -= 4; MW32((c),(c)->esp,(v)); } while(0)
#define POP32(c)    ( (c)->esp += 4, MR32((c),(c)->esp - 4) )

/* ---- float memory + x87 stack ---- */
#define MRF32(c,ea)    (*(float  *)((c)->mem + (uint32_t)(ea)))
#define MRF64(c,ea)    (*(double *)((c)->mem + (uint32_t)(ea)))
#define MWF32(c,ea,v)  (MRF32(c,ea) = (float )(v))
#define MWF64(c,ea,v)  (MRF64(c,ea) = (double)(v))
#define ST(n)       (c->st[((c)->fpu_top + (n)) & 7])         /* generated code names the CPU 'c' */
#define FPUSH(c,v)  do { (c)->fpu_top = ((c)->fpu_top - 1) & 7; (c)->st[(c)->fpu_top] = (v); } while(0)
#define FPOP(c)     do { (c)->fpu_top = ((c)->fpu_top + 1) & 7; } while(0)

/* comiss/fcomi-style ordered compare -> ZF/PF/CF (OF=SF=AF=0) */
static inline void fcompare(CPU *c, double a, double b){
    c->of = c->sf = c->af = 0;
    if (a != a || b != b)      { c->zf = c->pf = c->cf = 1; }   /* unordered (NaN) */
    else if (a > b)            { c->zf = 0; c->pf = 0; c->cf = 0; }
    else if (a < b)            { c->zf = 0; c->pf = 0; c->cf = 1; }
    else                       { c->zf = 1; c->pf = 0; c->cf = 0; }
}

/* ---- width helpers ---- */
static inline uint32_t maskw(int w){ return w==4 ? 0xffffffffu : (1u<<(w*8))-1u; }
static inline int      sbit(int w){ return w*8 - 1; }

static inline void set_zsp(CPU *c, uint32_t r, int w){
    r &= maskw(w);
    c->zf = (r == 0);
    c->sf = (r >> sbit(w)) & 1u;
    uint8_t p = (uint8_t)r; p ^= p>>4; p ^= p>>2; p ^= p>>1; c->pf = (~p) & 1u;
}

static inline uint32_t do_add(CPU *c, uint32_t a, uint32_t b, int w){
    uint32_t m=maskw(w); a&=m; b&=m;
    uint64_t f=(uint64_t)a + b; uint32_t r=(uint32_t)f & m;
    c->cf = (f >> (w*8)) & 1u;
    c->of = ((~(a^b) & (a^r)) >> sbit(w)) & 1u;
    c->af = ((a^b^r) >> 4) & 1u;
    set_zsp(c,r,w); return r;
}
static inline uint32_t do_sub(CPU *c, uint32_t a, uint32_t b, int w){
    uint32_t m=maskw(w); a&=m; b&=m; uint32_t r=(a-b)&m;
    c->cf = (a < b);
    c->of = (((a^b) & (a^r)) >> sbit(w)) & 1u;
    c->af = ((a^b^r) >> 4) & 1u;
    set_zsp(c,r,w); return r;
}
static inline uint32_t do_adc(CPU *c, uint32_t a, uint32_t b, int w){
    uint32_t m=maskw(w); a&=m; b&=m; uint32_t cin=c->cf;
    uint64_t f=(uint64_t)a + b + cin; uint32_t r=(uint32_t)f & m;
    c->cf = (f >> (w*8)) & 1u;
    c->of = ((~(a^b) & (a^r)) >> sbit(w)) & 1u;
    c->af = ((a^b^r) >> 4) & 1u;
    set_zsp(c,r,w); return r;
}
static inline uint32_t do_sbb(CPU *c, uint32_t a, uint32_t b, int w){
    uint32_t m=maskw(w); a&=m; b&=m; uint32_t cin=c->cf;
    uint32_t r=(a - b - cin) & m;
    c->cf = ((uint64_t)a < (uint64_t)b + cin);
    c->of = (((a^b) & (a^r)) >> sbit(w)) & 1u;
    c->af = ((a^b^r) >> 4) & 1u;
    set_zsp(c,r,w); return r;
}
static inline uint32_t do_logic(CPU *c, uint32_t r, int w){ /* and/or/xor/test */
    c->cf = 0; c->of = 0; c->af = 0; set_zsp(c,r,w); return r & maskw(w);
}
static inline uint32_t do_inc(CPU *c, uint32_t a, int w){ uint8_t k=c->cf; uint32_t r=do_add(c,a,1,w); c->cf=k; return r; }
static inline uint32_t do_dec(CPU *c, uint32_t a, int w){ uint8_t k=c->cf; uint32_t r=do_sub(c,a,1,w); c->cf=k; return r; }
static inline uint32_t do_neg(CPU *c, uint32_t a, int w){ return do_sub(c,0,a,w); }

/* shifts/rotates — count masked to 5 bits; count==0 leaves flags unchanged */
static inline uint32_t do_shl(CPU *c, uint32_t a, uint32_t n, int w){
    n&=31; if(!n) return a & maskw(w); uint32_t m=maskw(w); a&=m;
    c->cf = (n<=w*8) ? ((a >> (w*8 - n)) & 1u) : 0;
    uint32_t r=(a<<n)&m;
    if(n==1) c->of = (((r>>sbit(w))&1u) ^ c->cf);
    set_zsp(c,r,w); return r;
}
static inline uint32_t do_shr(CPU *c, uint32_t a, uint32_t n, int w){
    n&=31; if(!n) return a & maskw(w); uint32_t m=maskw(w); a&=m;
    c->cf = (a >> (n-1)) & 1u; uint32_t r=a>>n;
    if(n==1) c->of = (a>>sbit(w))&1u;
    set_zsp(c,r,w); return r;
}
static inline uint32_t do_sar(CPU *c, uint32_t a, uint32_t n, int w){
    n&=31; if(!n) return a & maskw(w); uint32_t m=maskw(w); a&=m;
    int32_t s = (int32_t)(a << (32 - w*8));        /* sign-extend to 32 */
    c->cf = (a >> (n-1)) & 1u;
    uint32_t r = ((uint32_t)(s >> (int)(n + 32 - w*8))) & m;
    if(n==1) c->of = 0;
    set_zsp(c,r,w); return r;
}
static inline uint32_t do_rol(CPU *c, uint32_t a, uint32_t n, int w){
    uint32_t bits=w*8; n&=(bits-1); uint32_t m=maskw(w); a&=m; if(!n) return a;
    uint32_t r=((a<<n)|(a>>(bits-n)))&m; c->cf=r&1u;
    if(n==1) c->of=((r>>sbit(w))&1u)^c->cf; return r;
}
static inline uint32_t do_ror(CPU *c, uint32_t a, uint32_t n, int w){
    uint32_t bits=w*8; n&=(bits-1); uint32_t m=maskw(w); a&=m; if(!n) return a;
    uint32_t r=((a>>n)|(a<<(bits-n)))&m; c->cf=(r>>sbit(w))&1u;
    if(n==1) c->of=((r>>sbit(w))&1u)^(((r>>(sbit(w)-1))&1u)); return r;
}
/* double-precision shifts (clang emits these for *3/2-style arithmetic) */
static inline uint32_t do_shld(CPU *c, uint32_t dst, uint32_t src, uint32_t cnt, int w){
    uint32_t m=maskw(w), bits=w*8; cnt&=31; if(!cnt) return dst&m; dst&=m; src&=m;
    uint32_t r=((dst<<cnt)|(src>>(bits-cnt)))&m;
    c->cf=(dst>>(bits-cnt))&1u;
    if(cnt==1) c->of=(((r>>sbit(w))&1u) ^ c->cf);
    set_zsp(c,r,w); return r;
}
static inline uint32_t do_shrd(CPU *c, uint32_t dst, uint32_t src, uint32_t cnt, int w){
    uint32_t m=maskw(w), bits=w*8; cnt&=31; if(!cnt) return dst&m; dst&=m; src&=m;
    uint32_t r=((dst>>cnt)|(src<<(bits-cnt)))&m;
    c->cf=(dst>>(cnt-1))&1u;
    if(cnt==1) c->of=(((dst>>sbit(w))&1u) ^ ((r>>sbit(w))&1u));
    set_zsp(c,r,w); return r;
}

/* mul/div write the accumulator pair (al/ax:dx/eax:edx). Division by zero traps. */
void divide_error(CPU *c);
static inline void acc_write(CPU *c, uint64_t lo, uint64_t hi, int w){
    if(w==1){ c->eax=(c->eax&0xffff0000u)|((uint32_t)(lo&0xff))|(((uint32_t)(hi&0xff))<<8); }
    else if(w==2){ c->eax=(c->eax&0xffff0000u)|((uint32_t)lo&0xffffu);
                   c->edx=(c->edx&0xffff0000u)|((uint32_t)hi&0xffffu); }
    else { c->eax=(uint32_t)lo; c->edx=(uint32_t)hi; }
}
static inline uint32_t acc_read(CPU *c, int w){
    return w==1 ? (c->eax&0xffu) : w==2 ? (c->eax&0xffffu) : c->eax;
}
static inline void do_mul(CPU *c, uint32_t src, int w){
    uint64_t a=acc_read(c,w), b=src&maskw(w), p=a*b;
    uint64_t hi = w==1 ? (p>>8) : w==2 ? (p>>16) : (p>>32);
    acc_write(c, p, hi, w);
    c->cf = c->of = (hi != 0);
}
static inline void do_imul1(CPU *c, uint32_t src, int w){
    int bits=w*8;
    int64_t sa = (int64_t)(acc_read(c,w) << (32-bits)) >> (32-bits);
    int64_t sb = (int64_t)(src       << (32-bits)) >> (32-bits);
    int64_t p = sa*sb; uint64_t lo=(uint64_t)p & maskw(w);
    uint64_t hi = w==1 ? ((uint64_t)p>>8) : w==2 ? ((uint64_t)p>>16) : ((uint64_t)p>>32);
    acc_write(c, lo, hi, w);
    int64_t trunc = (int64_t)(lo << (64-bits)) >> (64-bits);
    c->cf = c->of = (trunc != p);
}
/* two/three-operand imul: truncated product into dest width; CF/OF on overflow */
static inline uint32_t do_imul(CPU *c, uint32_t a, uint32_t b, int w){
    int bits=w*8;
    int64_t sa=(int64_t)(a<<(32-bits))>>(32-bits), sb=(int64_t)(b<<(32-bits))>>(32-bits);
    int64_t p=sa*sb; uint32_t r=(uint32_t)p & maskw(w);
    int64_t trunc=(int64_t)((uint64_t)r<<(64-bits))>>(64-bits);
    c->cf=c->of=(trunc!=p); return r;
}
static inline void do_div(CPU *c, uint32_t src, int w){
    uint32_t d=src&maskw(w); if(!d){ divide_error(c); return; }
    if(w==1){ uint32_t num=c->eax&0xffffu; uint32_t q=num/d,r=num%d;
              if(q>0xff){ divide_error(c); return; }
              c->eax=(c->eax&0xffff0000u)|(q&0xff)|((r&0xff)<<8); }
    else if(w==2){ uint32_t num=((c->edx&0xffffu)<<16)|(c->eax&0xffffu); uint32_t q=num/d,r=num%d;
              if(q>0xffff){ divide_error(c); return; }
              c->eax=(c->eax&0xffff0000u)|(q&0xffffu); c->edx=(c->edx&0xffff0000u)|(r&0xffffu); }
    else { uint64_t num=((uint64_t)c->edx<<32)|c->eax; uint64_t q=num/d,r=num%d;
              if(q>0xffffffffu){ divide_error(c); return; }
              c->eax=(uint32_t)q; c->edx=(uint32_t)r; }
}
static inline void do_idiv(CPU *c, uint32_t src, int w){
    int32_t d=(int32_t)(w==1?(int8_t)src:w==2?(int16_t)src:(int32_t)src);
    if(!d){ divide_error(c); return; }
    if(w==1){ int32_t num=(int16_t)(c->eax&0xffffu); int32_t q=num/d,r=num%d;
              c->eax=(c->eax&0xffff0000u)|(q&0xff)|((r&0xff)<<8); }
    else if(w==2){ int32_t num=(int32_t)(((c->edx&0xffffu)<<16)|(c->eax&0xffffu)); int32_t q=num/d,r=num%d;
              c->eax=(c->eax&0xffff0000u)|(q&0xffffu); c->edx=(c->edx&0xffff0000u)|(r&0xffffu); }
    else { int64_t num=(int64_t)(((uint64_t)c->edx<<32)|c->eax); int64_t q=num/d,r=num%d;
              c->eax=(uint32_t)q; c->edx=(uint32_t)r; }
}

/* unresolved indirect target / untranslated instruction */
void dispatch_indirect(CPU *c, uint32_t target);
void unsupported_insn(CPU *c, uint32_t addr, const char *why);
/* imported (DLL/kernel) function call, resolved by name at run time (see hle.h) */
void hle_call(CPU *c, const char *name);

#endif /* RECOMP_CPU_H */
