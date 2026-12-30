/*
 * replay: plays a file of controller inputs on machine.h. The way to compare it with `ratnes`.
 *
 *   replay ROM.bin PADS [--dot-offset N] [--get-first 0|1] [--trace OUT] [--compare TRACE] [--cover OUT] [--repeat N] [--show N]
 *
 * ROM.bin is lift.py's; PADS has one line a frame, "p1 p2" in hex, A in bit 0 to Right in bit 7. A trace
 * has 2,048 bytes of RAM a frame, as `ratnes` has them at the start of each vertical blank. --compare ends
 * with status 1 at the first frame that differs. --cover adds up how often each place of the program ran.
 */
#define RT_LATE
#define RT_COUNT
#ifdef COVER
#define RT_COVER
#endif
#include "machine.h"

#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static RtRom rom;
static u32 cover[4u * RT_PRG]; /* by the 8 KiB slot it was seen in, then by place */

static void sample(const Ctx *c, u8 out[2048]) {
    memcpy(out, c->s->ram, 2048);
    for (u32 i = c->late; i > 0; i--) out[c->late_at[i - 1u]] = c->late_old[i - 1u];
}

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (double)t.tv_sec + 1e-9 * (double)t.tv_nsec; }

int main(int argc, char **argv) {
    const char *trace = 0, *compare = 0, *cov = 0;
    unsigned dot = 0, get = 0, repeat = 1, show = 12;
    if (argc < 3) { fprintf(stderr, "usage: replay ROM.bin PADS [options]; see replay.c\n"); return 2; }
    for (int i = 3; i + 1 < argc; i += 2) {
        if (!strcmp(argv[i], "--dot-offset")) dot = (unsigned)atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--get-first")) get = (unsigned)atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--trace")) trace = argv[i + 1];
        else if (!strcmp(argv[i], "--compare")) compare = argv[i + 1];
        else if (!strcmp(argv[i], "--cover")) cov = argv[i + 1];
        else if (!strcmp(argv[i], "--repeat")) repeat = (unsigned)atoi(argv[i + 1]);
        else if (!strcmp(argv[i], "--show")) show = (unsigned)atoi(argv[i + 1]);
        else { fprintf(stderr, "bad option %s\n", argv[i]); return 2; }
    }
    FILE *f = fopen(argv[1], "rb");
    if (!f || fread(&rom, sizeof rom, 1, f) != 1) { fprintf(stderr, "cannot read %s\n", argv[1]); return 2; }
    fclose(f);
    FILE *in = fopen(argv[2], "r"), *out = trace ? fopen(trace, "wb") : 0, *ref = compare ? fopen(compare, "rb") : 0;
    if (!in || (trace && !out) || (compare && !ref)) { fprintf(stderr, "cannot open a file\n"); return 2; }
    size_t n = 0, room = 1u << 20;
    u8 (*pads)[2] = malloc(room * 2u);
    unsigned p1, p2;
    while (n < room && fscanf(in, "%x %x", &p1, &p2) == 2) { pads[n][0] = (u8)p1; pads[n++][1] = (u8)p2; }
    static RtState s;
    Ctx c;
    memset(&c, 0, sizeof c);
#ifdef COVER
    c.cover = cover;
#endif
    double began = now();
    size_t same = 0, frames = 0;
    for (unsigned r = 0; r < repeat; r++) for (size_t i = 0; i < n; i++) {
        u32 e;
        if (i == 0) e = rt_init(&c, &rom, &s, 0, dot, get);
        else { rt_context(&c, &rom, &s, pads[i][0], pads[i][1]); e = rt_frame(&c); }
        if (e) { printf("frame %zu: error %u at %08X\n", i, e, c.err_at); return 3; }
        frames++;
        u8 have[2048], want[2048];
        if (out || ref) sample(&c, have);
        if (out) fwrite(have, 1, 2048, out);
        if (!ref) continue;
        if (fread(want, 1, 2048, ref) != 2048) { ref = 0; continue; }
        if (!memcmp(have, want, 2048)) { same++; continue; }
        unsigned bad = 0;
        printf("frame %zu differs (pc %04X):", i, s.pc);
        for (int k = 0; k < 2048; k++) if (have[k] != want[k] && bad++ < show) printf(" %04X=%02X/%02X", k, have[k], want[k]);
        printf(" (%u bytes, mine/theirs)\n", bad);
        return 1;
    }
    double sec = now() - began;
    printf("%zu frames, %.0f a second, %.0f instructions a frame, %.1f %% of them translated", frames, (double)frames / sec, (double)c.instrs / (double)frames, c.instrs ? 100.0 * (double)c.inside / (double)c.instrs : 0.0);
    if (compare) printf(", %zu frames equal", same);
    printf("\n");
    if (cov) {
        f = fopen(cov, "wb");
        if (!f || fwrite(cover, 4, 4u * RT_PRG, f) != 4u * RT_PRG) { fprintf(stderr, "cannot write %s\n", cov); return 2; }
        fclose(f);
    }
    return 0;
}
