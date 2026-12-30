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
#define LONG_AT(p, i) (((const u64 *)(p))[i])
#define COPY(d, s) do { *(d) = *(s); } while (0)
#else
#define FROM const
#define PADS const
#define INTO
FN u64 LONG_AT(const void *p, u32 i) { u64 w; memcpy(&w, (const u8 *)p + 8u * i, 8); return w; }
#define COPY(d, s) memcpy(d, s, sizeof(RtState))
#endif

#include "goal.h"

FN u32 mixed(u32 h) { h ^= h >> 16; h *= 0x85EBCA6Bu; h ^= h >> 13; h *= 0xC2B2AE35u; return h ^ h >> 16; }

/* 64 bits of the memory that the search looks at (SEEK_MASK), of the board and of the picture's settings.
 * Each 8 bytes are multiplied half by half and added up in one of eight sums, as XXH3 does it, so nothing
 * has to wait for the step before: https://github.com/Cyan4973/xxHash/blob/dev/doc/xxhash_spec.md */
TABLE u64 SEEK_SALT[8] = {
    0xBE4BA423396CFEB8ul, 0x1CAD21F72C81017Cul, 0xDB979083E96DD4DEul, 0x1F67B3B7A4A44072ul,
    0x78E5C0CC4EE679CBul, 0x2172FFCC7DD05A82ul, 0x8E2443F7744608B8ul, 0x4C263A81E69035E0ul};
#define SUM_UP(where, words, mask) \
    for (i = 0; i < (words); i += 8u) { \
        for (k = 0; k < 8u; k++) { \
            const u64 d = LONG_AT(where, i + k) & (mask), v = d ^ (SEEK_SALT[k] + i * 0x9E3779B97F4A7C15ul); \
            sum[k] += (v & 0xFFFFFFFFul) * (v >> 32) + (d << 32 | d >> 32); \
        } \
        if ((i & 120u) == 120u) for (k = 0; k < 8u; k++) sum[k] = (sum[k] ^ sum[k] >> 47 ^ SEEK_SALT[k]) * 0x9E3779B1ul; \
    }
FN void key_of(const RtState *s, u32 pad, u32 key[2]) {
    u64 sum[8];
    u32 i, k;
    for (k = 0; k < 8u; k++) sum[k] = SEEK_SALT[k ^ 5u];
    SUM_UP(s->ram, 256u, SEEK_MASK[i + k])
#if RT_WRAM
    SUM_UP(s->wram, RT_WRAM / 8u, SEEK_WRAM_MASK[i + k])
#endif
#if SEEK_PICTURE && !RT_PLAIN
    SUM_UP(s->nt, sizeof(s->nt) / 8u, ~(u64)0)
#endif
    sum[0] ^= s->b[0] | (u32)s->b[1] << 8 | (u32)s->b[2] << 16 | (u32)s->b[3] << 24;
    sum[1] ^= s->b[4] | (u32)s->b[5] << 8 | (u32)s->ctrl << 16 | (u32)s->mask << 24;
    sum[2] ^= s->pc | (u32)s->s << 16 | (u32)s->nmi << 24;
    (void)pad;
    u64 h = 0x9E3779B185EBCA87ul;
    for (k = 0; k < 8u; k++) { h ^= sum[k]; h ^= h >> 33; h *= 0xC2B2AE3D27D4EB4Ful; h ^= h >> 29; }
    h *= 0x165667B19E3779F9ul;
    h ^= h >> 32;
    key[0] = (u32)h;
    key[1] = (u32)(h >> 32);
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
