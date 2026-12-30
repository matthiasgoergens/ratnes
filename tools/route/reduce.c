/*
 * reduce: which calls can a search leave out? Built by route.py with the goal.h of one question.
 *
 *   reduce ROM.bin START.pads RUNS FRAMES SEED PAD,PAD,.. bold|safe THREADS < CALLS
 *
 * With RT_PLAIN, START is a file of beam --hand. CALLS has the place of a JSR on each line, in the order to try them. A call is replaced by three NOPs. It
 * stays out if RUNS random ways to press the pads, FRAMES long from the end of START, still show the same:
 * `safe` compares all memory that the question doesn't ignore, `bold` only its score, goal, dead and niche.
 * Prints the places that can go, one a line, and on stderr the instructions a frame before and after.
 *
 * That is a test and no proof. Whatever a search finds with a reduced program is played on the whole one.
 */
#define RT_COUNT
#include "machine.h"
#include "layer.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>

static RtRom rom;
static RtState begin;
static u16 pads[256], *way;
static u32 inputs, runs, frames, bold, threads;
static u64 *want, instrs;
static u32 stop_run, failed;

/* What a frame shows, or 0 when the run ends there. */
static u64 seen(const RtState *s, u32 pad, u32 e) {
    if (e) return 2;
    if (seek_dead(s, pad)) return 0;
    if (bold) return (u64)(u32)seek_score(s, pad) << 32 | (seek_niche(s, pad) & 0xFFFFu) << 8 | (seek_goal(s, pad) ? 4u : 0u) | 1u;
    u32 key[2];
    Child c;
    judge(s, pad, 0, &c);
    memcpy(key, c.key, 8);
    return ((u64)key[1] << 32 | key[0]) | 1u;
}

static void *play(void *arg) {
    const int learn = arg != 0;
    u64 did = 0;
    for (;;) {
        const u32 r = __atomic_fetch_add(&stop_run, 1, __ATOMIC_RELAXED);
        if (r >= runs || __atomic_load_n(&failed, __ATOMIC_RELAXED)) break;
        RtState s = begin;
        Ctx c;
        memset(&c, 0, sizeof c);
        for (u32 f = 0; f < frames; f++) {
            const u32 pad = way[r * frames + f];
            rt_context(&c, &rom, &s, pad & 255u, pad >> 8);
            const u32 e = rt_frame(&c);
            const u64 v = seen(&s, pad, e);
            if (learn) want[r * frames + f] = v;
            else if (v != want[r * frames + f]) { __atomic_store_n(&failed, 1, __ATOMIC_RELAXED); break; }
            if (!v || v == 2) break;
        }
        did += c.instrs;
    }
    __atomic_fetch_add(&instrs, did, __ATOMIC_RELAXED);
    return 0;
}
static int same(int learn) {
    pthread_t t[256];
    stop_run = failed = 0; instrs = 0;
    for (u32 i = 0; i < threads; i++) if (pthread_create(&t[i], 0, play, learn ? &rom : 0)) exit(2);
    for (u32 i = 0; i < threads; i++) pthread_join(t[i], 0);
    return !failed;
}

int main(int argc, char **argv) {
    if (argc != 9) { fprintf(stderr, "usage: see reduce.c\n"); return 2; }
    FILE *f = fopen(argv[1], "rb");
    if (!f || fread(&rom, sizeof rom, 1, f) != 1 || !(f = fopen(argv[2], "r"))) { fprintf(stderr, "reduce: cannot read a file\n"); return 2; }
    runs = (u32)atoi(argv[3]); frames = (u32)atoi(argv[4]);
    u32 seed = (u32)atoi(argv[5]);
    for (char *t = strtok(argv[6], ","); t && inputs < 256; t = strtok(0, ",")) pads[inputs++] = (u16)strtoul(t, 0, 16);
    bold = !strcmp(argv[7], "bold");
    threads = (u32)atoi(argv[8]);
    if (!inputs || !runs || !frames || !threads || threads > 256) return 2;
    Ctx c;
    unsigned a, b;
#if RT_PLAIN
    static u8 given[RT_HAND + 1];
    if (!rt_hand_in(&begin, given, fread(given, 1, sizeof given, f))) { fprintf(stderr, "reduce: the start is not for this game\n"); return 2; }
    (void)c; (void)a; (void)b;
#else
    if (rt_init(&c, &rom, &begin, 0, 0, 0)) return 2;
    for (int first = 1; fscanf(f, "%x %x", &a, &b) == 2; first = 0) if (!first) { rt_context(&c, &rom, &begin, a, b); if (rt_frame(&c)) { fprintf(stderr, "reduce: the start stops\n"); return 2; } }
#endif
    way = malloc(2u * runs * frames); want = calloc((size_t)runs * frames, 8);
    for (u32 r = 0; r < runs; r++) {
        u32 left = 0, pad = 0;
        for (u32 i = 0; i < frames; i++, left--) {
            if (!left) { seed = seed * 1664525u + 1013904223u; pad = pads[(seed >> 8) % inputs]; seed = seed * 1664525u + 1013904223u; left = 1u + (seed >> 12) % (seed >> 28 < 8u ? 6u : 40u); }
            way[r * frames + i] = (u16)pad;
        }
    }
    same(1);
    const u64 before = instrs;
    u64 after = instrs;
    size_t played = 0;
    for (size_t i = 0; i < (size_t)runs * frames; i++) played += want[i] != 0;
    u32 at, tried = 0, out = 0;
    while (scanf("%u", &at) == 1) {
        if (at + 3u > RT_PRG || rom.prg[at] != 0x20u) continue;
        const u8 was[3] = {rom.prg[at], rom.prg[at + 1u], rom.prg[at + 2u]};
        rom.prg[at] = rom.prg[at + 1u] = rom.prg[at + 2u] = 0xEAu;
        tried++;
        if (same(0) && instrs <= after) { printf("%u\n", at); out++; after = instrs; }
        else memcpy(&rom.prg[at], was, 3);
    }
    fprintf(stderr, "%u of %u calls can be left out: %.0f instructions a frame instead of %.0f, over %zu frames of %u runs\n", out, tried, (double)after / (double)played, (double)before / (double)played, played, runs);
    return 0;
}
