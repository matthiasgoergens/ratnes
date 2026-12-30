/*
 * lifted.h: how translated code runs. Included by machine.h if RT_LIFTED is defined.
 *
 * blocks.inc (translate.py) holds the program in the macros below. A block does what the interpreter does,
 * to the cycle. It runs only while its instructions end before `lim`, the first cycle in which something
 * else can happen: the vertical blank, a dot to leave out, a byte for the sample channel. Everything rare
 * is left to the interpreter: LEAVE stores the registers and gives up at the start of an instruction.
 *
 * For the processor each block is a function, and one jumps to the next with a tail call, so that the
 * registers of the 6502 stay in registers. In OpenCL C they are the cases of one switch.
 */
#ifndef ROUTE_LIFTED_H
#define ROUTE_LIFTED_H

/* The first cycle that a block must not run past. 0 after an error or at a sprite DMA. */
FN u32 rt_limit(const Ctx *c) {
    const u32 stop = quiet_until(c), ask = dmc_next(c->s);
    return c->err || c->s->oam || c->fork == 2u ? 0u : stop < ask ? stop : ask;
}

SLOW u32 lifted_read(Ctx *c, u32 ad, u32 cyc) { return rt_read(c, ad, cyc); }
SLOW void lifted_write(Ctx *c, u32 ad, u32 m, u32 cyc) {
#if RT_WRAM
    if (ad >= 0x6000u && rt_wram_on(c)) { RT_WRAM_AT(c->s, ad) = (u8)m; return; }
#endif
    write_io(c, ad, m, cyc);
}

#ifdef RT_COUNT
#define INSTR c->inside++
#else
#define INSTR (void)0
#endif
#define RAM(e) ram[e]
#define PRG(e) c->rom->prg[e]
#define PRG_MAPPED(e) c->rom->prg[rt_place(c, (e))]
#define ZPW(e) (ram[e] | (u32)ram[((e) + 1u) & 0xFFu] << 8)
#define NZ(v) nz = (v)
#define VF c->vf
#define ID c->r.id
#define T(n) t += (n)
#define FLAGS ((nz & 0x180u ? 0x80u : 0u) | VF << 6 | FU | ID | (nz & 0xFFu ? 0u : FZ) | cf)
#define PUSH(v) do { ram[0x100u | sp] = (u8)(v); sp = (sp - 1u) & 0xFFu; } while (0)
#define PULL(v) do { sp = (sp + 1u) & 0xFFu; v = ram[0x100u | sp]; } while (0)
#define CALL(hi, lo) do { ram[0x100u | sp] = hi; ram[0x100u | ((sp - 1u) & 0xFFu)] = lo; sp = (sp - 2u) & 0xFFu; } while (0)
#define POP_PC(ad) do { ad = ram[0x100u | ((sp + 1u) & 0xFFu)] | (u32)ram[0x100u | ((sp + 2u) & 0xFFu)] << 8; sp = (sp + 2u) & 0xFFu; ad = (ad + 1u) & 0xFFFFu; } while (0)
#define BACK do { POP_PC(ad); GO(ad); } while (0)
#define BACK_TO(pc, n) do { POP_PC(ad); if (UNLIKELY(ad != (pc))) { T(n); GO(ad); } } while (0)
#define WHEN(e) if (e)
#define UNLESS(e) if (!(e))
#define CHECK(n, pc) if (UNLIKELY(t + (n) > lim)) LEAVE(pc)
#define ADDS(v) do { const u32 v_ = (v), s_ = a + v_ + cf; VF = (~(a ^ v_) & (a ^ s_)) >> 7 & 1u; cf = s_ >> 8; a = s_ & 0xFFu; nz = a; } while (0)
#define DO_ORA a |= m; nz = a
#define DO_AND a &= m; nz = a
#define DO_EOR a ^= m; nz = a
#define DO_ADC ADDS(m)
#define DO_SBC ADDS(m ^ 0xFFu)
#define DO_CMP cf = a >= m; nz = (a - m) & 0xFFu
#define DO_CPX cf = x >= m; nz = (x - m) & 0xFFu
#define DO_CPY cf = y >= m; nz = (y - m) & 0xFFu
#define DO_BIT nz = (m & a) | (m & 0x80u) << 1; VF = m >> 6 & 1u
#define DO_LDA a = m; nz = m
#define DO_LDX x = m; nz = m
#define DO_LDY y = m; nz = m
/* Memory that isn't known when the block is made. After a register was used, `lim` may be another. */
#define READ_IO(pc, n, act) do { INSTR; T(n); m = lifted_read(c, ad, t - 1u); if (ad < 0x6000u) lim = rt_limit(c); act } while (0)
#define READ_ANY(pc, n, act) do { INSTR; T((n) + over); \
    if (ad < 0x2000u) m = ram[ad & 0x7FFu]; else if (ad >= 0x8000u) m = PRG_MAPPED(ad); \
    else { m = lifted_read(c, ad, t - 1u); lim = rt_limit(c); } act } while (0)
#define WRITE_IO(pc, n, act) do { INSTR; act T(n); lifted_write(c, ad, m, t - 1u); if (ad < 0x6000u) lim = rt_limit(c); } while (0)
#define WRITE_ANY(pc, n, act) do { if (UNLIKELY(ad >= 0x8000u)) LEAVE(pc); INSTR; act T(n); \
    if (ad < 0x2000u) ram[ad & 0x7FFu] = (u8)m; else { lifted_write(c, ad, m, t - 1u); lim = rt_limit(c); } } while (0)
#define RMW_IO(pc, n, act) LEAVE(pc)
#define RMW_ANY(pc, n, act) do { if (UNLIKELY(ad >= 0x2000u)) LEAVE(pc); INSTR; T(n); m = ram[ad & 0x7FFu]; act ram[ad & 0x7FFu] = (u8)m; } while (0)

/* The block that begins at an address, or 0. rom->block: its number and the 8 KiB slot it was made for. */
FN u32 rt_block_at(const Ctx *c, u32 pc) {
    if (pc < 0x8000u) return 0;
    const u32 e = c->rom->block[rt_place(c, pc)];
    return (e >> 30) == (pc >> 13 & 3u) ? e & 0x3FFFFFFFu : 0u;
}

#ifndef __OPENCL_VERSION__
#if defined(__clang__) && __has_attribute(preserve_none)
#define BLOCK_FN static __attribute__((preserve_none, noinline)) void
#define BLOCK_TYPE __attribute__((preserve_none)) void
#else
#define BLOCK_FN static __attribute__((noinline)) void
#define BLOCK_TYPE void
#endif
#define BLOCK_ARGS Ctx *c, u8 *ram, u32 t, u32 lim, u32 a, u32 x, u32 y, u32 sp, u32 nz, u32 cf
#define BLOCK_PASS c, ram, t, lim, a, x, y, sp, nz, cf
typedef BLOCK_TYPE BlockFn(BLOCK_ARGS);
#define JUMP_ON __attribute__((musttail)) return

BLOCK_FN rt_leave(BLOCK_ARGS) {
    (void)ram; (void)lim;
    c->r.a = a; c->r.x = x; c->r.y = y; c->r.sp = sp; c->r.nz = nz; c->r.cf = cf; c->r.cyc = t;
}

#define DECLARE(n) BLOCK_FN b_##n(BLOCK_ARGS);
#define RT_DECLARE
#include "blocks.inc"
#undef RT_DECLARE
#undef DECLARE

static BlockFn *const RT_FN[];
#define TO(n) JUMP_ON b_##n(BLOCK_PASS)
#define LEAVE(at) do { c->r.pc = (at); JUMP_ON rt_leave(BLOCK_PASS); } while (0)
#define GO(at) do { const u32 at_ = (at), n_ = rt_block_at(c, at_); if (UNLIKELY(!n_)) LEAVE(at_); JUMP_ON RT_FN[n_](BLOCK_PASS); } while (0)
#define BLOCK(n, pc, most) BLOCK_FN b_##n(BLOCK_ARGS) { u32 m = 0, ad = 0, by = 0, over = 0; (void)m; (void)ad; (void)by; (void)over; CHECK(most, pc);
#define END }
#include "blocks.inc"
#undef BLOCK
#undef END

#define RT_DECLARE
#define DECLARE(n) b_##n,
static BlockFn *const RT_FN[] = {rt_leave,
#include "blocks.inc"
};
#undef RT_DECLARE
#undef DECLARE

/* Runs translated code from r->pc if there is any. 1 if it ran. */
FN u32 rt_blocks(Ctx *c, Regs *r, u32 lim) {
    const u32 n = rt_block_at(c, r->pc), from = r->cyc;
    if (!n) return 0;
    c->vf = r->vf; c->r.id = r->id; c->r.pc = r->pc;
    RT_FN[n](c, c->s->ram, r->cyc, lim, r->a, r->x, r->y, r->sp, r->nz, r->cf);
    const u32 vf = c->vf;
    *r = c->r;
    r->vf = vf;
    return r->cyc != from;
}
#endif
#endif
