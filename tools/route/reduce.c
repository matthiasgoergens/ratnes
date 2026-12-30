/*
 * reduce: which calls can a search leave out? Built by route.py with the goal.h of one question.
 *
 *   reduce ROM.bin START.pads RUNS FRAMES SEED PAD,PAD,.. bold|safe THREADS WAYS < CALLS
 *
 * With RT_PLAIN, START is a file of beam --hand. CALLS has the place of a JSR on each line, in the order to try
 * them. A call is replaced by three NOPs. It stays out if every run still shows the same: `safe` compares all
 * memory that the question doesn't ignore, `bold` only its score, goal, dead and niche. There are RUNS random ways
 * to press the pads, FRAMES long from the end of START, and those in the file WAYS: "way N", then two hex numbers
 * for each frame. The first N frames of such a way are played on the whole program, and only the rest is compared.
 * "test" instead of "way N": the way is played from its start when all calls have been tried. If it comes out wrong, it
 * becomes a way like the others, up to a second after the fault, and the calls that are out are tried again on it, for up
 * to ROUNDS_ times. If one of them has to come back, the calls that it leads to are tried in its place.
 *
 * A call matters only to the runs that come past it, so only those are played again.
 *
 * With RT_PLAIN and `bold` slice.h then looks for single instructions that can go. Its result is played on the runs
 * and the tests in the same way.
 *
 * Prints the places it has tried, each with 1 if the call can go and 0 if it has to stay, then "= PLACE BYTE" for each
 * byte of the program that is another now, and on stderr the instructions a frame before and after.
 *
 * That is a test and no proof. Whatever a search finds with a reduced program is played on the whole one.
 */
#define RT_COUNT
#define RT_COVER
#if RT_PLAIN
#define RT_SLICE
#endif
#include "machine.h"
#if RT_PLAIN /* slice.h wants to know what the question looks at */
static u32 slice_saw(u32 at);
#define RAM_AT(a) s->ram[slice_saw((a) & 0x7FFu)]
#if RT_WRAM
#define WRAM_AT(a) s->wram[slice_saw(0x6000u | ((a) & (RT_WRAM - 1u))) & (RT_WRAM - 1u)]
#else
#define WRAM_AT(a) 0u
#endif
#endif
#include "layer.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>

#define CALLS_ 4096u
#define RUNS_ 65536u
#define WAYS_ (1u << 24)
#define ROUNDS_ 40u

static RtRom rom;
static RtState begin;
static u16 pads[256], *way;
static u32 inputs, runs, bold, threads;
/* A run: where its inputs are, how many, and how many of them come before the comparison; the state after those;
 * the instructions it took, takes on trial and took in the whole program; and whether it is played now. */
typedef struct { size_t at, n, before; RtState from; u64 took, takes, whole; u8 now; } Run;
static Run *run;
static u32 calls[CALLS_], calls_n;
enum { HIDDEN, OUT, NEEDED }; /* a call: no run has come to it, it is left out, or it was tried and has to stay */
static u8 how[CALLS_], known_needed[CALLS_]; /* known_needed: an earlier round found that it has to stay */
static Run *test; /* `takes` is then the frame of the first fault */
static u32 tests, next_test;
static RtRom entire;
static u8 *past, *passes; /* [run * CALLS_ + call]: does the run come past the call; the same for the program on trial */
static u64 *want;
static u32 next_run, failed;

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

/* A run ends before a frame that the whole program gives up, for example because its work doesn't fit into a frame. A
 * shorter program may well finish it. The search takes out such ways itself. */
static void *play(void *arg) {
    const int learn = arg != 0;
    u32 *cover = calloc(4u * RT_PRG, 4);
    if (!cover) exit(2);
    for (;;) {
        const u32 r = __atomic_fetch_add(&next_run, 1, __ATOMIC_RELAXED);
        if (r >= runs || __atomic_load_n(&failed, __ATOMIC_RELAXED)) break;
        if (!learn && !run[r].now) continue;
        Ctx c;
        memset(&c, 0, sizeof c);
        RtState s = learn ? begin : run[r].from;
        const size_t first = run[r].at + run[r].before, end = run[r].at + run[r].n;
        u64 started = 0;
        for (size_t f = learn ? run[r].at : first; f < end; f++) {
            if (f == first) { run[r].from = s; started = c.instrs; c.cover = cover; }
            const u32 pad = way[f];
            rt_context(&c, &rom, &s, pad & 255u, pad >> 8);
            const u32 e = rt_frame(&c);
            seek_on(&s, pad);
            const u64 v = seen(&s, pad, e);
            if (learn) want[f] = v;
            if (learn && v == 2) {
                run[r].n = f - run[r].at; want[f] = 0;
                if (f <= first) { run[r].before = 0; run[r].from = begin; started = 0; }
                break;
            } else if (v != want[f]) { __atomic_store_n(&failed, 1, __ATOMIC_RELAXED); break; }
            if (!v || v == 2) break;
        }
        run[r].takes = c.instrs - started;
        for (u32 k = 0; k < calls_n; k++) {
            u32 n = 0;
            for (u32 q = 0; q < 4u; q++) { n |= cover[q * RT_PRG + calls[k]]; cover[q * RT_PRG + calls[k]] = 0; }
            passes[(size_t)r * CALLS_ + k] = n != 0;
        }
    }
    free(cover);
    return 0;
}
/* The whole program and the reduced one side by side, on the tests. */
static void *check(void *arg) {
    (void)arg;
    for (;;) {
        const u32 r = __atomic_fetch_add(&next_test, 1, __ATOMIC_RELAXED);
        if (r >= tests) return 0;
        Ctx c, d;
        memset(&c, 0, sizeof c); memset(&d, 0, sizeof d);
        RtState s = begin, t = begin;
        test[r].takes = test[r].n;
        for (size_t f = 0; f < test[r].n; f++) {
            const u32 pad = way[test[r].at + f];
            rt_context(&c, &entire, &s, pad & 255u, pad >> 8);
            rt_context(&d, &rom, &t, pad & 255u, pad >> 8);
            const u32 e = rt_frame(&c), g = rt_frame(&d);
            seek_on(&s, pad); seek_on(&t, pad);
            const u64 v = seen(&s, pad, e);
            if (v == 2) break;
            if (v != seen(&t, pad, g)) { test[r].takes = f; break; }
            if (!v) break;
        }
    }
}
/* Moves up to 8 of the tests that come out wrong to the runs, those with the earliest faults. 0 if all are right. */
static u32 learn_more(void) {
    pthread_t t[256];
    u32 took = 0;
    next_test = 0;
    for (u32 i = 0; i < threads; i++) if (pthread_create(&t[i], 0, check, 0)) exit(2);
    for (u32 i = 0; i < threads; i++) pthread_join(t[i], 0);
    while (took < 8u && runs < RUNS_) {
        u32 k = tests;
        for (u32 r = 0; r < tests; r++) if (test[r].takes < test[r].n && (k == tests || test[r].takes < test[k].takes)) k = r;
        if (k == tests) break;
        run[runs] = test[k];
        run[runs].before = 0;
        if (test[k].takes + 60u < test[k].n) run[runs].n = test[k].takes + 60u;
        runs++; took++;
        test[k].takes = test[k].n;
    }
    return took;
}
/* Plays the runs that are marked; or all from number `from` on, to learn what is wanted. */
static int same(int learn, u32 from) {
    pthread_t t[256];
    next_run = from; failed = 0;
    for (u32 i = 0; i < threads; i++) if (pthread_create(&t[i], 0, play, learn ? &rom : 0)) exit(2);
    for (u32 i = 0; i < threads; i++) pthread_join(t[i], 0);
    return !failed;
}
static void keep(void) {
    for (u32 r = 0; r < runs; r++) if (run[r].now) { run[r].took = run[r].takes; memcpy(past + (size_t)r * CALLS_, passes + (size_t)r * CALLS_, calls_n); }
}
static void leave_out(u32 at) { rom.prg[at] = rom.prg[at + 1u] = rom.prg[at + 2u] = 0xEAu; }
static void put_back(u32 at) { memcpy(&rom.prg[at], &entire.prg[at], 3); }
static u64 all(void) { u64 n = 0; for (u32 r = 0; r < runs; r++) n += run[r].took; return n; }

/* Leaves call k out if all is still well with the runs from number `from` on that come past it. */
static void try_without(u32 k, u32 from) {
    u64 took = 0, takes = 0;
    u32 some = 0;
    for (u32 r = 0; r < runs; r++) { run[r].now = r >= from && past[(size_t)r * CALLS_ + k]; if (run[r].now) { some = 1; took += run[r].took; } }
    if (!some) { if (how[k] == OUT) leave_out(calls[k]); return; }
    leave_out(calls[k]);
    const int ok = same(0, 0);
    for (u32 r = 0; r < runs; r++) if (run[r].now) takes += run[r].takes;
    if (ok && takes <= took) { how[k] = OUT; keep(); }
    else { how[k] = NEEDED; put_back(calls[k]); }
}

#if RT_PLAIN
static int children_only; /* a run is one input from a right state, and only what tells its children has to be right */
static void needs_of_children(u8 *need);
#include "slice.h"

/* ---- the program for the children
 *
 * beam.c only asks a reduced program what each input makes of a state that is right, and plays the winners on the whole
 * program. So nothing has to be right from frame to frame, and the answer may be wrong now and then. This one is tried on
 * right states from the tests, with all inputs. It has to get right what the question shows, and all memory that the frame
 * changes and a later frame needs, because the key of a child is made of that. (Which children of one state are equal is not
 * enough: what changes in the same way for all of them would keep its old value, and children of two states would seem equal.)
 * What the reduced program itself often has wrong, because calls are out that the question doesn't need, may be wrong here too. */
enum { TRIES_ = 12000 };
typedef struct { RtState from; u64 took, takes; u8 now, wrong; } Try; /* wrong: how many of its children */
static Try *try_;
static u32 tries, stride;
static u16 *tell;         /* the memory that has to be right in a child */
static u32 tells;
static u8 changes[65536];
static u32 off[65536];    /* by place in tell: in how many children the reduced program has it wrong */
static u8 *all_right;     /* [(try * inputs + input) * tells]: what the whole program leaves there, while off is counted */
static u64 *right;        /* [try * inputs + input]: what child_seen says of the whole program */

static u8 byte_at(const RtState *s, u32 at) {
#if RT_WRAM
    if (at >= 0x6000u) return s->wram[at - 0x6000u];
#endif
    return s->ram[at & 2047u];
}
static void *gather(void *arg) {
    (void)arg;
    for (;;) {
        const u32 r = __atomic_fetch_add(&next_test, 1, __ATOMIC_RELAXED);
        if (r >= tests) return 0;
        Ctx c;
        memset(&c, 0, sizeof c);
        RtState s = begin;
        for (size_t f = 0; f < test[r].n; f++) {
            if (f % SEEK_HOLD == 0 && (f / SEEK_HOLD + r) % stride == 0) {
                const u32 t = __atomic_fetch_add(&tries, 1, __ATOMIC_RELAXED);
                if (t < TRIES_ / inputs + 1u) try_[t] = (Try){s, 0, 0, 1, 0};
            }
            const u32 pad = way[test[r].at + f];
            rt_context(&c, &entire, &s, pad & 255u, pad >> 8);
            const u32 e = rt_frame(&c);
            seek_on(&s, pad);
            if (!seen(&s, pad, e) || e) break;
        }
    }
}
/* The child of a state. The result is what `seen` says of its last frame. */
static u64 child_of(Ctx *c, const RtRom *of, RtState *s, u32 pad) {
    u64 v = 1;
    for (u32 h = 0; h < SEEK_HOLD && v != 0 && v != 2 && !(v & 4u); h++) {
        rt_context(c, of, s, pad & 255u, pad >> 8);
        const u32 e = rt_frame(c);
        seek_on(s, pad);
        v = seen(s, pad, e);
    }
    return v;
}
/* Plays the tries that are marked, on `entire` to learn what is right, or on `rom`. With `changes` to be filled if tells is 0. */
static void *play_tries(void *arg) {
    const int learn = arg != 0;
    u32 *cover = calloc(4u * RT_PRG, 4);
    u8 *bytes = malloc((size_t)inputs * (tells + 1u));
    RtState *child = malloc(inputs * sizeof *child);
    if (!cover || !bytes || !child) exit(2);
    for (;;) {
        const u32 t = __atomic_fetch_add(&next_run, 1, __ATOMIC_RELAXED);
        if (t >= tries) break;
        if (!try_[t].now) continue;
        Ctx c;
        memset(&c, 0, sizeof c);
        c.cover = cover;
        try_[t].wrong = 0;
        for (u32 i = 0; i < inputs; i++) {
            child[i] = try_[t].from;
            u64 v = child_of(&c, learn ? &entire : &rom, &child[i], pads[i]);
            u8 *b = bytes + (size_t)i * tells;
            if (v != 0 && v != 2) {
                for (u32 k = 0; k < tells; k++) { b[k] = byte_at(&child[i], tell[k]); v = (v ^ b[k]) * 0x9E3779B185EBCA87ull; v ^= v >> 29; }
                v |= 1u << 3 | 1u; /* neither 0 nor 2 */
                if (!tells) {
                    for (u32 k = 0; k < 2048u; k++) if (try_[t].from.ram[k] != child[i].ram[k]) changes[k] = 1;
#if RT_WRAM
                    for (u32 k = 0; k < RT_WRAM; k++) if (try_[t].from.wram[k] != child[i].wram[k]) changes[0x6000u + k] = 1;
#endif
                }
            } else for (u32 k = 0; k < tells; k++) b[k] = (u8)v;
            if (learn) right[(size_t)t * inputs + i] = v;
            if (all_right && tells) {
                u8 *whole_ = all_right + ((size_t)t * inputs + i) * tells;
                if (learn) memcpy(whole_, b, tells);
                else for (u32 k = 0; k < tells; k++) if (whole_[k] != b[k]) __atomic_fetch_add(&off[k], 1, __ATOMIC_RELAXED);
            }
            try_[t].wrong += right[(size_t)t * inputs + i] != v && right[(size_t)t * inputs + i] != 2u;
        }
        try_[t].takes = c.instrs;
        for (u32 k = 0; k < calls_n; k++) {
            u32 n = 0;
            for (u32 q = 0; q < 4u; q++) { n |= cover[q * RT_PRG + calls[k]]; cover[q * RT_PRG + calls[k]] = 0; }
            passes[(size_t)t * CALLS_ + k] = n != 0;
        }
    }
    free(cover); free(bytes); free(child);
    return 0;
}
static void on_tries(int learn) {
    pthread_t t[256];
    next_run = 0;
    for (u32 i = 0; i < threads; i++) if (pthread_create(&t[i], 0, play_tries, learn ? &rom : 0)) exit(2);
    for (u32 i = 0; i < threads; i++) pthread_join(t[i], 0);
}
static u32 count_wrong(void) { u32 n = 0; for (u32 t = 0; t < tries; t++) n += try_[t].wrong; return n; }
static void take_tries(void) { for (u32 t = 0; t < tries; t++) if (try_[t].now) { try_[t].took = try_[t].takes; memcpy(past + (size_t)t * CALLS_, passes + (size_t)t * CALLS_, calls_n); } }
static double each_takes(void) { u64 n = 0; for (u32 t = 0; t < tries; t++) n += try_[t].took; return (double)n / tries / inputs; }
static void needs_of_children(u8 *need) { for (u32 k = 0; k < tells; k++) need[tell[k]] = 1; }
static void what_tells(void) {
    tells = 0;
    for (u32 q = 0; q < 0x8000u; q++) if (lives_on[q] && changes[q]) tell[tells++] = (u16)q;
}

/* Changes rom, if there is something to gain. The calls that are out now stay out. `took`: its instructions a frame. */
static void for_children(double took) {
    const RtRom before = rom;
    u32 frames = 0;
    for (u32 r = 0; r < tests; r++) frames += (u32)(test[r].n / SEEK_HOLD);
    const u32 room_ = TRIES_ / inputs + 1u;
    stride = frames / room_ + 1u;
    try_ = malloc(room_ * sizeof *try_);
    tell = malloc(2u * 65536u); right = malloc(8u * (size_t)room_ * inputs);
    if (!try_ || !tell || !right) exit(2);
    /* Where the search has met something that an earlier program for the children had wrong: an eighth of all tries. */
    u32 met = 0;
    for (u32 r = 0; r < runs; r++) met += run[r].before && run[r].n - run[r].before == SEEK_HOLD;
    if (met) for (u32 r = 0; r < runs; r++) if (run[r].before && run[r].n - run[r].before == SEEK_HOLD)
        for (u32 i = 0; i < room_ / 8u / met + 1u && tries < room_ / 4u; i++) try_[tries++] = (Try){run[r].from, 0, 0, 1, 0};
    next_test = 0;
    on_all(gather);
    if (tries > room_) tries = room_;
    if (tries < 40u) { fprintf(stderr, "for the children nothing more: only %u states to try it on\n", tries); return; }
    on_tries(1);
    what_tells();
    const RtRom sliced_ = rom;
    all_right = malloc((size_t)tries * inputs * tells + 1u);
    if (!all_right) exit(2);
    on_tries(1);
    rom = sliced_;
    on_tries(0);
    free(all_right); all_right = 0;
    u32 kept_ = 0, often = 0;
    for (u32 k = 0; k < tells; k++) if (off[k] <= tries * inputs / 400u) tell[kept_++] = tell[k]; else often++;
    tells = kept_;
    on_tries(1);
    rom = entire;
    for (u32 k = 0; k < calls_n; k++) if (how[k] == OUT) leave_out(calls[k]);
    on_tries(0);
    take_tries();
    const u32 children = tries * inputs, first = count_wrong(), most = first + children / 100u;
    u8 *was = malloc(tries);
    if (!was) exit(2);
    u32 bad = first, more = 0;
    for (u32 k = 0; k < calls_n; k++) {
        if (how[k] == OUT) continue;
        u64 now_ = 0, then = 0;
        u32 some = 0;
        for (u32 t = 0; t < tries; t++) { try_[t].now = past[(size_t)t * CALLS_ + k]; was[t] = try_[t].wrong; if (try_[t].now) { some++; now_ += try_[t].took; } }
        if (!some) { if (how[k] == NEEDED) leave_out(calls[k]); continue; }
        leave_out(calls[k]);
        on_tries(0);
        for (u32 t = 0; t < tries; t++) if (try_[t].now) then += try_[t].takes;
        const u32 bad_ = count_wrong();
        const double saves = now_ > then ? (double)(now_ - then) / tries / inputs / each_takes() : 0;
        if (getenv("ROUTE_TRIES") && saves > 0.002) fprintf(stderr, "%05X saves %.1f %%, %d more of %u wrong\n", calls[k], 100. * saves, (int)bad_ - (int)bad, children);
        if (now_ > then && bad_ <= most && (bad_ <= bad || (double)(bad_ - bad) / children <= 0.05 * saves)) { bad = bad_; more++; take_tries(); }
        else { put_back(calls[k]); for (u32 t = 0; t < tries; t++) try_[t].wrong = was[t]; }
    }
    for (u32 t = 0; t < tries; t++) try_[t].now = 1;
    /* Now single instructions. */
    const RtRom unsliced = rom;
    runs = 0;
    for (u32 i = 0; i < inputs; i++) for (u32 h = 0; h < SEEK_HOLD; h++) way[i * SEEK_HOLD + h] = pads[i];
    for (u32 t = 0; t < tries; t++) for (u32 i = 0; i < inputs && runs < RUNS_; i++)
        if (right[(size_t)t * inputs + i] != 2u) run[runs++] = (Run){i * SEEK_HOLD, SEEK_HOLD, 0, try_[t].from, 0, 0, 0, 1};
    children_only = 1;
    u32 out = slice();
    on_tries(0);
    if (count_wrong() > bad + children / 200u) { rom = unsliced; out = 0; on_tries(0); }
    take_tries();
    const double takes = each_takes();
    if (takes > 0.9 * took) rom = before;
    fprintf(stderr, "for the children %s: %u more calls and %u instructions out, %.0f instructions a frame, wrong in %.2f %% of %u tries (%.2f %% before), %u bytes have to be right, %u are not right before either\n",
            takes > 0.9 * took ? "nothing more" : "less is enough", more, out, takes, 100. * count_wrong() / children, children, 100. * first / children, tells, often);
    free(was);
}
#endif

int main(int argc, char **argv) {
    if (argc != 10) { fprintf(stderr, "usage: see reduce.c\n"); return 2; }
    FILE *f = fopen(argv[1], "rb");
    if (!f || fread(&rom, sizeof rom, 1, f) != 1 || !(f = fopen(argv[2], "r"))) { fprintf(stderr, "reduce: cannot read a file\n"); return 2; }
    runs = (u32)atoi(argv[3]);
    const u32 frames = (u32)atoi(argv[4]);
    u32 seed = (u32)atoi(argv[5]);
    for (char *t = strtok(argv[6], ","); t && inputs < 256; t = strtok(0, ",")) pads[inputs++] = (u16)strtoul(t, 0, 16);
    bold = !strcmp(argv[7], "bold");
    threads = (u32)atoi(argv[8]);
    if (!inputs || !runs || runs > 1024u || !frames || frames > 4096u || !threads || threads > 256) return 2;
    Ctx c;
    unsigned a, b;
#if RT_PLAIN
    static u8 given[RT_HAND + 1];
    if (!rt_hand_in(&begin, given, fread(given, 1, sizeof given, f))) { fprintf(stderr, "reduce: the start is not for this game\n"); return 2; }
    (void)c; (void)a; (void)b;
#else
    memset(&c, 0, sizeof c); /* no counters yet */
    if (rt_init(&c, &rom, &begin, 0, RT_DOT_OFFSET, RT_GET_FIRST)) return 2;
    for (int first = 1; fscanf(f, "%x %x", &a, &b) == 2; first = 0) if (!first) { rt_context(&c, &rom, &begin, a, b); if (rt_frame(&c)) { fprintf(stderr, "reduce: the start stops\n"); return 2; } }
#endif
    for (u32 stays_; calls_n < CALLS_ && scanf("%u %u", &calls[calls_n], &stays_) == 2; )
        if (calls[calls_n] + 3u <= RT_PRG && rom.prg[calls[calls_n]] == 0x20u) { known_needed[calls_n] = stays_ != 0; how[calls_n++] = stays_ ? NEEDED : HIDDEN; }
    size_t n = 0;
    way = malloc(2u * (size_t)WAYS_);
    run = malloc(RUNS_ * sizeof *run);
    if (!way || !run) return 2;
    for (u32 r = 0; r < runs; r++) {
        u32 left = 0, pad = 0;
        run[r].at = n; run[r].n = frames; run[r].before = 0;
        for (u32 i = 0; i < frames; i++, left--) {
            if (!left) { seed = seed * 1664525u + 1013904223u; pad = pads[(seed >> 8) % inputs]; seed = seed * 1664525u + 1013904223u; left = 1u + (seed >> 12) % (seed >> 28 < 8u ? 6u : 40u); }
            way[n++] = (u16)pad;
        }
    }
    if (!(f = fopen(argv[9], "r"))) { fprintf(stderr, "reduce: cannot read the ways\n"); return 2; }
    char line[64];
    test = malloc(RUNS_ * sizeof *test);
    Run *to = 0;
    while (fgets(line, sizeof line, f)) {
        unsigned x, y;
        const int is_test = !strncmp(line, "test", 4);
        if (is_test || !strncmp(line, "way", 3)) {
            if ((is_test ? tests : runs) == RUNS_) break;
            to = is_test ? &test[tests++] : &run[runs++];
            to->at = n; to->n = 0; to->before = is_test ? 0 : strtoull(line + 3, 0, 10);
        } else if (to && n < WAYS_ && sscanf(line, "%x %x", &x, &y) == 2) { way[n++] = (u16)(x | y << 8); to->n++; }
    }
    fclose(f);
    want = calloc(n, 8);
    entire = rom;
    past = calloc(RUNS_, CALLS_); passes = calloc(RUNS_, CALLS_);
    if (!want || !past || !passes) return 2;
#if RT_PLAIN
    static RtRom unsliced;
    u32 left_out = 0;
    u64 sliced = 0;
#endif
    u32 round_ = 0, known = 0; /* the runs before `known` are right with the calls that are out now */
    for (;; round_++) {
        for (u32 r = known; r < runs; r++) if (run[r].before >= run[r].n) run[r].before = 0;
        /* What is wanted of the new runs, from the whole program. Then the calls that are out are tried again, on them. */
        rom = entire;
        same(1, known);
        for (u32 r = 0; r < runs; r++) run[r].now = r >= known;
        keep();
        for (u32 r = known; r < runs; r++) run[r].whole = run[r].took;
        for (u32 k = 0; k < calls_n; k++) if (how[k] == OUT) try_without(k, known);
        for (u32 r = 0; r < runs; r++) run[r].now = 1;
        if (!same(0, 0)) {
            if (!known) { fprintf(stderr, "reduce: the program reads its own calls as data\n"); return 2; }
            known = 0; /* with some calls back in, an earlier run is wrong: everything again */
            for (u32 k = 0; k < calls_n; k++) how[k] = known_needed[k] ? NEEDED : HIDDEN;
            continue;
        }
        keep();
        /* A call that came back may lead to others, which nobody has tried. */
        for (u32 k = 0; k < calls_n; k++) if (how[k] == HIDDEN) try_without(k, 0);
        known = runs;
#if RT_PLAIN
        if (bold && !RT_RAM_CODE && !getenv("ROUTE_NO_SLICE")) {
            unsliced = rom;
            left_out = slice();
            for (u32 r = 0; r < runs; r++) run[r].now = 1;
            if (!same(0, 0)) { fprintf(stderr, "reduce: single instructions can't be left out here\n"); if (getenv("ROUTE_SLICE_WRONG")) where_wrong(&unsliced); rom = unsliced; left_out = 0; }
            sliced = 0;
            for (u32 r = 0; r < runs; r++) sliced += run[r].takes;
        }
#endif
        if (!tests || round_ >= ROUNDS_ || !learn_more()) break;
    }
    u64 before = 0;
    size_t played = 0;
    for (u32 r = 0; r < runs; r++) { before += run[r].whole; for (size_t i = run[r].before; i < run[r].n; i++) played += want[run[r].at + i] != 0; }
    u32 out = 0, tried = 0;
    for (u32 k = 0; k < calls_n; k++) if (how[k] != HIDDEN) { printf("%u %d\n", calls[k], how[k] == OUT); tried++; out += how[k] == OUT; }
    fprintf(stderr, "%u of %u calls can be left out: %.0f instructions a frame instead of %.0f, over %zu frames of %u runs and %u tests, in %u rounds\n",
            out, tried, (double)all() / (double)played, (double)before / (double)played, played, runs, tests, round_ + 1u);
#if RT_PLAIN
    if (left_out) fprintf(stderr, "%u single instructions can be left out too: %.0f instructions a frame\n", left_out, (double)sliced / (double)played);
#endif
    for (u32 p = 0; p < RT_PRG; p++) if (rom.prg[p] != entire.prg[p]) printf("= %u %u\n", p, rom.prg[p]);
#if RT_PLAIN
    if (left_out && tests && !getenv("ROUTE_NO_CHILDREN")) {
        const RtRom all_ways = rom;
        for_children((double)sliced / (double)played);
        for (u32 p = 0; p < RT_PRG; p++) if (rom.prg[p] != all_ways.prg[p]) printf("~ %u %u\n", p, rom.prg[p]);
    }
#endif
    return 0;
}
