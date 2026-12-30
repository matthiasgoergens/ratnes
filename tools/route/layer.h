/*
 * layer.h: one step of the search for one state, for the processor and for the graphics card.
 *
 * `expand` plays one state on with every input and judges what comes out. It keeps no machines: a judged
 * child is 16 bytes, so millions of them fit anywhere. When the best are chosen, `follow` plays those
 * again to have their machines. goal.h (route.py) has what the user wants: seek_score, seek_goal, seek_dead,
 * seek_niche, seek_key and SEEK_HOLD, the number of frames an input is held.
 */
#ifndef ROUTE_LAYER_H
#define ROUTE_LAYER_H

typedef struct {
    u32 key[2]; /* equal for states that the search takes for the same */
    i32 score;
    u32 info;   /* bits 0-15 the niche, 16-18 below, 24-31 the machine's error */
} Child;
enum { CHILD_DROP = 1 << 16, CHILD_GOAL = 1 << 17, CHILD_SAME = 1 << 18 /* as the first child: not computed */ };

#ifdef __OPENCL_VERSION__
#define FROM __global const
#define PADS __global const
#define INTO __global
#define WORD_AT(p, i) (((const u32 *)(p))[i])
#define COPY(d, s) do { *(d) = *(s); } while (0)
#else
#define FROM const
#define PADS const
#define INTO
FN u32 WORD_AT(const void *p, u32 i) { u32 w; memcpy(&w, (const u8 *)p + 4u * i, 4); return w; }
#define COPY(d, s) memcpy(d, s, sizeof(RtState))
#endif

#include "goal.h"

FN u32 turned(u32 v, u32 n) { return v << n | v >> (32u - n); }
FN u32 mixed(u32 h) { h ^= h >> 16; h *= 0x85EBCA6Bu; h ^= h >> 13; h *= 0xC2B2AE35u; return h ^ h >> 16; }

/* 64 bits of the words of memory that the search looks at (SEEK_MASK), and of the board and the picture's settings. */
FN void key_of(const RtState *s, u32 pad, u32 key[2]) {
    u32 h[8], i, k;
    for (k = 0; k < 8u; k++) h[k] = 0x9E3779B9u * (k + 1u);
    for (i = 0; i < 512u; i += 8u)
        for (k = 0; k < 8u; k++) h[k] = turned(h[k] ^ (WORD_AT(s->ram, i + k) & SEEK_MASK[i + k]) * 0xCC9E2D51u, 13u) * 5u + 0xE6546B64u;
#if RT_WRAM
    for (i = 0; i < RT_WRAM / 4u; i += 8u)
        for (k = 0; k < 8u; k++) h[k] = turned(h[k] ^ (WORD_AT(s->wram, i + k) & SEEK_WRAM_MASK[i + k]) * 0xCC9E2D51u, 13u) * 5u + 0xE6546B64u;
#endif
#if SEEK_PICTURE
    for (i = 0; i < sizeof(s->nt) / 4u; i += 8u)
        for (k = 0; k < 8u; k++) h[k] = turned(h[k] ^ WORD_AT(s->nt, i + k) * 0xCC9E2D51u, 13u) * 5u + 0xE6546B64u;
#endif
    h[0] ^= s->b[0] | (u32)s->b[1] << 8 | (u32)s->b[2] << 16 | (u32)s->b[3] << 24;
    h[1] ^= s->b[4] | (u32)s->b[5] << 8 | (u32)s->ctrl << 16 | (u32)s->mask << 24;
    h[2] ^= s->pc | (u32)s->s << 16 | (u32)s->nmi << 24;
    (void)pad;
    u32 a = 0, b = 0x1B873593u;
    for (k = 0; k < 8u; k++) { a = mixed(a ^ h[k]) + b; b = turned(b, 5u) * 0x2545F491u ^ h[k]; }
    key[0] = mixed(a ^ b >> 7);
    key[1] = mixed(b ^ a);
}

FN void judge(const RtState *s, u32 pad, u32 e, INTO Child *out) {
    Child v;
    v.key[0] = v.key[1] = 0; v.score = 0; v.info = CHILD_DROP | e << 24;
    if (!e && !seek_dead(s, pad)) {
        key_of(s, pad, v.key);
        v.score = seek_score(s, pad);
        v.info = (seek_niche(s, pad) & 0xFFFFu) | (seek_goal(s, pad) ? CHILD_GOAL : 0u);
    }
    *out = v;
}

/* One frame after another from a single place in the code: a graphics card then has one copy of the machine
 * to compile, and its lanes stay together. `mid` and `s` are room for two machines. */
FN void expand(ROMQ RtRom *rom, FROM RtState *from, RtState *mid, RtState *s, PADS u16 *pads, u32 n, INTO Child *out) {
    Ctx c, fork;
    u32 how = RT_FORKED, i = 0, frames = 0, pad = 0, go = 0; /* go: 0 up to the pads, 1 an input's first frame, 2 a later one */
    COPY(mid, from);
    rt_context(&c, rom, mid, 0, 0);
    c.fork = 1;
    rt_begin(&c);
    for (;;) {
        u32 e = rt_go(&c);
        if (go == 0u) { how = e; fork = c; }
        else {
            frames++;
            if (!e && frames < SEEK_HOLD && !seek_goal(s, pad)) go = 2;
            else { judge(s, pad, e, &out[i]); i++; go = 0; }
        }
        if (go == 0u) { /* the next input */
            if (i == n) return;
            pad = pads[i];
            frames = 0;
            go = 1;
            if (how == RT_FORKED) {
                COPY(s, mid);
                c = fork;
                c.s = s;
                rt_choose(&c, pad & 255u, pad >> 8);
                continue;
            }
            if (how == RT_OK && SEEK_HOLD == 1) { /* the pads were not read: the first child is all of them */
                judge(mid, pad, 0, &out[0]);
                for (i = 1; i < n; i++) {
                    Child v;
                    v.key[0] = v.key[1] = 0; v.score = 0; v.info = CHILD_DROP | CHILD_SAME;
                    out[i] = v;
                }
                return;
            }
            COPY(s, from);
            if (how != RT_OK && how != RT_NO_FORK) { for (; i < n; i++) judge(s, pad, how, &out[i]); return; }
        }
        rt_context(&c, rom, s, pad & 255u, pad >> 8);
        rt_begin(&c);
    }
}

FN u32 follow(ROMQ RtRom *rom, RtState *s, u32 pad) {
    for (u32 n = 0;;) {
        Ctx c;
        rt_context(&c, rom, s, pad & 255u, pad >> 8);
        rt_begin(&c);
        const u32 e = rt_go(&c);
        if (e || ++n >= SEEK_HOLD || seek_goal(s, pad)) return e;
    }
}
#endif
