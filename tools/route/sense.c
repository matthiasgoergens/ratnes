/*
 * sense: which bytes of memory decide how the score comes out? For `niche = auto` in route.py.
 *
 *   sense ROM.bin START WAYS PADS THREADS < ADDRESSES
 *
 * It stops every few frames on the ways in the file WAYS and plays some random inputs from there. Then it does the same
 * with one byte of memory 1 larger, and 1 smaller, for each address (hexadecimal, on stdin), and looks whether the score at
 * the end is another, or whether only one of the two gets that far. For each address it prints in how many of a thousand such
 * pairs it was, and whether the byte was the same at all stops: then it can't tell two states apart, and isn't tried. The number
 * of frames goes to stderr.
 *
 * START is the --hand file of beam.c with RT_PLAIN, else the inputs from power-on.
 */
#include "machine.h"
#include "layer.h"
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { AHEAD = 24, TRIES = 4, STOPS = 128, MOST_ = 1 << 20, BYTES_ = 1 << 14 };

static RtRom rom;
static u16 pads[256];
static u32 inputs, bytes, next_job;
static u32 at[BYTES_], changed[BYTES_], varies[BYTES_], pairs;
static RtState *stop;
static u32 stops;
static pthread_mutex_t one = PTHREAD_MUTEX_INITIALIZER;

static u8 *byte_at(RtState *s, u32 a) {
#if RT_WRAM
    if (a >= 0x6000u) return &RT_WRAM_AT(s, a);
#endif
    return &s->ram[a & 0x7FFu];
}
static u32 play(RtState *s, u32 pad) {
    Ctx c;
    rt_context(&c, &rom, s, pad & 255u, pad >> 8);
    const u32 e = rt_frame(&c);
    seek_on(s, pad);
    return e;
}
/* The score after the inputs. 0 if the run ends before. */
static int comes_to(RtState s, const u16 *way, i32 *score) {
    for (u32 i = 0; i < AHEAD; i++) if (play(&s, way[i]) || seek_dead(&s, way[i])) return 0;
    *score = seek_score(&s, way[AHEAD - 1]);
    return 1;
}
static void *work(void *arg) {
    u32 *mine = calloc(bytes + 1, 4), n = 0;
    (void)arg;
    if (!mine) exit(2);
    for (;;) {
        const u32 job = __atomic_fetch_add(&next_job, 1, __ATOMIC_RELAXED);
        if (job >= stops * TRIES) break;
        u32 seed = job * 2654435761u + 12345u, left = 0, pad = 0;
        u16 way[AHEAD];
        for (u32 i = 0; i < AHEAD; i++, left--) {
            if (!left) { seed = seed * 1664525u + 1013904223u; pad = pads[(seed >> 8) % inputs]; left = 1u + (seed >> 20) % 12u; }
            way[i] = (u16)pad;
        }
        i32 with, without;
        if (!comes_to(stop[job / TRIES], way, &without)) continue; /* it says nothing */
        n++;
        for (u32 k = 0; k < bytes; k++) for (u32 less = 0; varies[k] && less < 2u; less++) {
            RtState s = stop[job / TRIES];
            *byte_at(&s, at[k]) += less ? 255u : 1u;
            mine[k] += !comes_to(s, way, &with) || with != without;
        }
    }
    pthread_mutex_lock(&one);
    for (u32 k = 0; k < bytes; k++) changed[k] += mine[k];
    pairs += 2u * n;
    pthread_mutex_unlock(&one);
    free(mine);
    return 0;
}

int main(int argc, char **argv) {
    static RtState begin, s;
    static u16 way[MOST_];
    static u32 first[4096 + 1];
    if (argc != 6) { fprintf(stderr, "usage: see sense.c\n"); return 2; }
    FILE *f = fopen(argv[1], "rb");
    if (!f || fread(&rom, sizeof rom, 1, f) != 1 || !(f = fopen(argv[2], "r"))) { fprintf(stderr, "sense: cannot read a file\n"); return 2; }
#if RT_PLAIN
    static u8 given[RT_HAND + 1];
    if (!rt_hand_in(&begin, given, fread(given, 1, sizeof given, f))) { fprintf(stderr, "sense: the start is not for this game\n"); return 2; }
#else
    static Ctx c;
    unsigned a, b;
    if (rt_init(&c, &rom, &begin, 0, RT_DOT_OFFSET, RT_GET_FIRST)) return 2;
    for (int skip = 1; fscanf(f, "%x %x", &a, &b) == 2; skip = 0) if (!skip && play(&begin, a | b << 8)) { fprintf(stderr, "sense: the start stops\n"); return 2; }
#endif
    fclose(f);
    if (!(f = fopen(argv[3], "r"))) { fprintf(stderr, "sense: cannot read the ways\n"); return 2; }
    char line[64];
    u32 ways = 0, n = 0;
    while (fgets(line, sizeof line, f)) {
        unsigned x, y;
        if (!strncmp(line, "way", 3)) { if (ways == 4096u) break; first[ways++] = n; }
        else if (ways && n < MOST_ && sscanf(line, "%x %x", &x, &y) == 2) way[n++] = (u16)(x | y << 8);
    }
    fclose(f);
    first[ways] = n;
    for (char *t = strtok(argv[4], ","); t && inputs < 256; t = strtok(0, ",")) pads[inputs++] = (u16)strtoul(t, 0, 16);
    const u32 threads = (u32)atoi(argv[5]);
    while (bytes < BYTES_ && scanf("%x", &at[bytes]) == 1) bytes++;
    if (!inputs || !threads || threads > 256 || !n) return 2;
    /* the stops, evenly over all ways */
    const u32 step = n / STOPS + 1u;
    stop = malloc((STOPS + 1u) * sizeof *stop);
    if (!stop) return 2;
    for (u32 w = 0; w < ways; w++) {
        s = begin;
        for (u32 i = first[w]; i < first[w + 1u]; i++) {
            if (i % step == step / 2u && stops < STOPS) stop[stops++] = s;
            if (play(&s, way[i])) break;
        }
    }
    for (u32 k = 0; k < bytes; k++) for (u32 i = 1; i < stops; i++) varies[k] |= *byte_at(&stop[i], at[k]) != *byte_at(&stop[0], at[k]);
    pthread_t t[256];
    for (u32 i = 0; i < threads; i++) if (pthread_create(&t[i], 0, work, 0)) return 2;
    for (u32 i = 0; i < threads; i++) pthread_join(t[i], 0);
    u64 tried = 0;
    for (u32 k = 0; k < bytes; k++) tried += varies[k];
    fprintf(stderr, "%llu\n", (unsigned long long)(tried * pairs * AHEAD)); /* the frames, or a few less if some runs ended before */
    for (u32 k = 0; k < bytes; k++) printf("%X %u %u\n", at[k], pairs ? (u32)(1000ull * changed[k] / pairs) : 0u, varies[k]);
    return 0;
}
