/*
 * mend.h: a part of beam.c. A search that begins in the middle of a run which is known, and looks for a way to be ahead of it:
 * --run FILE [--way FILE] --from N --window N --windows N [--lens BYTES]. improve.py puts many of them together.
 *
 * The files have inputs after the start, one line for each layer of the search. The search begins after the first N of --way, or
 * else of --run. After every window it looks who is ahead of the run: a state is, by L layers, if its score is at least the
 * highest that the run has had L layers later. Behind the best of them, one for each niche, it plays the rest of the run: as it
 * is, and with some inputs left out. If that arrives sooner, or at the same time with a higher score, it is the answer. If no rest
 * fits, because a timer or an enemy is elsewhere, the search goes on, and ends when nobody is ahead or its windows are used
 * up. Then the way to the state that was ahead last goes to OUT.ahead, for others to begin from.
 *
 * So a state is as good as another here if the score says so and the rest of the run arrives from it. Its memory is not compared:
 * a counter of frames alone makes it different.
 */
#ifndef ROUTE_MEND_H
#define ROUTE_MEND_H

enum { TRIED_STATES = 16, BEHIND = 32 /* a rest that is behind the run for so many layers is given up */, LOOKS = 16 };
static struct {
    u16 *pad;
    i32 *top;          /* the highest score after so many inputs or fewer */
    size_t n, from, window, windows, hold;
    int arrives, niches; /* do they tell states apart? */
    u64 frames;        /* played here */
    size_t until, left_out, length; /* the answer: where the old run goes on, and how long the new one is */
    i32 ends;          /* its score at the goal */
} road = {.windows = 1, .hold = 1};

static size_t read_way(const char *path, u16 **way) {
    FILE *f = fopen(path, "r");
    size_t n = 0, space = 0;
    if (!f) die("cannot read the --run or --way file");
    for (unsigned a, b; fscanf(f, "%x %x", &a, &b) == 2; n++) {
        if (n == space && !(*way = realloc(*way, 2 * (space = 2 * space + 1024)))) die("not enough memory");
        (*way)[n] = (u16)(a | b << 8);
    }
    fclose(f);
    return n;
}
/* --lens 86:0,CE:3: niches by this memory instead of the question's, here without the lowest 3 bits of $CE. */
static void read_lens(char *v) {
    for (char *t = strtok(v, ","); t && lens.n < LENS_BYTES; t = strtok(0, ","), lens.n++)
        if (sscanf(t, "%x:%u", &lens.at[lens.n], &lens.less[lens.n]) != 2 || lens.less[lens.n] > 7u) die("a bad --lens");
}
/* One layer more on the whole program: what came_out says. */
static u32 play_on(const Layer *l, RtState *s, u16 pad) {
    static const Child nothing;
    road.frames += SEEK_HOLD;
    if (l->again) return l->again(&blocks, s, pad, &nothing);
    follow(&rom, s, pad);
    return came_out(s, pad, &nothing);
}
/* Plays the run, and leaves in `s` the state from which the search begins. */
static void play_known(const Layer *l, RtState *s, const u16 *way) {
    RtState t = *s;
    const u32 niche = niche_of(&t, 0);
    if (!(road.top = malloc(4 * (road.n + 1)))) die("not enough memory");
    road.top[0] = seek_score(&t, 0);
    for (size_t i = 0; i < road.n && !road.arrives; i++) {
        if (i == road.from && !way) *s = t;
        const u32 r = play_on(l, &t, road.pad[i]);
        if (r & (CAME_STOPPED | CAME_DEAD)) { road.n = i; break; }
        const i32 v = seek_score(&t, road.pad[i]);
        road.top[i + 1] = v > road.top[i] ? v : road.top[i];
        road.niches |= niche_of(&t, road.pad[i]) != niche;
        if (r & CAME_GOAL) { road.arrives = 1; road.n = i + 1; road.ends = v; }
    }
    road.length = road.n;
    if (way) for (size_t i = 0; i < road.from; i++) if (play_on(l, s, way[i]) & (CAME_STOPPED | CAME_DEAD)) die("the --way stops");
}
/* The highest score of the run by layer `at`. After its end it stands still. */
static i32 top_at(size_t at) { return road.top[at < road.n ? at : road.n]; }
/* By how many layers is a state with this score ahead at layer `at`? *near: where to look first, and what was found. Whoever
 * is further than a run that doesn't arrive is always ahead. */
static size_t ahead_by(i32 score, size_t at, size_t *near) {
    size_t k = *near > at ? *near : at;
    if (!road.arrives && score > road.top[road.n]) return at < road.n ? road.n - at + 1 : 1;
    if (k > road.n) k = road.n;
    while (k > at && top_at(k) > score) k--;
    while (k < road.n && top_at(k + 1) <= score) k++;
    *near = k;
    return k > at && top_at(k) <= score ? k - at : 0;
}
/* The states that are worth going on from: that which is ahead the most, and the last one that is ahead by half of that. */
typedef struct { size_t by, at, n; i32 score; u16 *way; } Reach;
static Reach most, last;
/* Beyond the end of a run that doesn't arrive the score counts, and then the time. */
static int beyond(i32 score) { return !road.arrives && score > road.top[road.n]; }
static int is_more(size_t by, size_t at, i32 score) {
    if (!most.by) return 1;
    if (beyond(score) || beyond(most.score)) return score > most.score || (score == most.score && at < most.at);
    return by > most.by || (by == most.by && at > most.at);
}
static void keep_reach(Reach *r, size_t by, i32 score, u32 k, size_t less, size_t rest) {
    r->by = by; r->score = score; r->n = depth + rest; r->at = road.from + r->n;
    if (!(r->way = realloc(r->way, 2 * r->n + 2))) die("not enough memory");
    way_to(depth, k, r->way);
    for (size_t i = 0; i < rest; i++) { const size_t g = road.from + depth + i + less; r->way[depth + i] = road.pad[g < road.n ? g : road.n - 1]; }
}
static void reached(size_t by, i32 score, u32 k, size_t less, size_t rest) {
    const size_t at = road.from + depth + rest;
    if (!by) return;
    if (is_more(by, at, score)) keep_reach(&most, by, score, k, less, rest);
    if (2 * last.by < most.by || (2 * by >= most.by && at > last.at)) keep_reach(&last, by, score, k, less, rest);
}
/* The rest of the run from state k of this layer, without the next `less` inputs. Is it the best so far? */
static int rest_fits(const Layer *l, u32 k, size_t less) {
    const size_t at = road.from + depth;
    RtState s = l->states[k];
    size_t near = at, by[2] = {0, 0}, n[2] = {0, 0};
    i32 score[2] = {0, 0};
    for (size_t i = at, behind = 0; i < road.length && behind < BEHIND; i++) {
        const u16 pad = road.pad[i + less < road.n ? i + less : road.n - 1];
        const u32 r = play_on(l, &s, pad);
        if (r & (CAME_STOPPED | CAME_DEAD)) break;
        const i32 v = seek_score(&s, pad);
        if (r & CAME_GOAL) {
            if (i + 1 == road.length && v <= road.ends) return 0;
            road.length = i + 1; road.ends = v; road.until = at; road.left_out = less;
            return 1;
        }
        const size_t b = ahead_by(v, i + 1, &near);
        behind = v < top_at(i + 1) ? behind + 1 : 0;
        if (b && b >= by[0]) { by[0] = b; n[0] = i + 1 - at; score[0] = v; }
        if (b && 2 * b >= by[0]) { by[1] = b; n[1] = i + 1 - at; score[1] = v; }
    }
    for (u32 i = 0; i < 2u; i++) reached(by[i], score[i], k, less, n[i]);
    return 0;
}
/* The states of the layer that was just reached, the best first. */
typedef struct { i32 score; u32 niche, at; } Front;
static int by_front(const void *x, const void *y) {
    const Front *a = x, *b = y;
    return a->score != b->score ? (a->score > b->score ? -1 : 1) : a->at < b->at ? -1 : a->at > b->at;
}
static void write_run(const char *path, const char *end, const u16 *way, size_t n, size_t rest, size_t length) {
    char name[4096];
    snprintf(name, sizeof name, "%s%s", path, end);
    FILE *f = fopen(name, "w");
    if (!f) die("cannot write the result");
    for (size_t i = 0; i < n; i++) fprintf(f, "%x %x\n", way[i] & 255, way[i] >> 8);
    for (size_t i = rest; i < length; i++) { const u16 p = road.pad[i + road.left_out < road.n ? i + road.left_out : road.n - 1]; fprintf(f, "%x %x\n", p & 255, p >> 8); }
    fclose(f);
}
/* Who is ahead in this layer? At the end of a window, tries the rest of the run behind the best states. Is one the answer? Then
 * it is written to `out`. *over: nobody is ahead at the end of a window, or it was the last. */
static int mend(const Layer *l, const char *out, int *over) {
    const size_t at = road.from + depth;
    Front *all = malloc((l->n + 1) * sizeof *all);
    if (!all) die("not enough memory");
    for (size_t i = 0; i < l->n; i++) {
        const u32 pad = pads[past[depth - 1].p[i].input];
        all[i] = (Front){seek_score(&l->states[i], pad), niche_of(&l->states[i], pad), (u32)i};
    }
    qsort(all, l->n, sizeof *all, by_front);
    size_t near = at, tried = 0, best = l->n;
    if (l->n) reached(ahead_by(all[0].score, at, &near), all[0].score, all[0].at, 0, 0);
    if (depth % road.window) { free(all); return 0; }
    u32 niche[TRIED_STATES];
    for (size_t i = 0; road.arrives && i < l->n && tried < TRIED_STATES && all[i].score > top_at(at); i++) {
        size_t k = 0;
        while (k < tried && niche[k] != all[i].niche) k++;
        if (road.niches && k < tried) continue;
        niche[tried++] = all[i].niche;
        const size_t by = ahead_by(all[i].score, at, &near);
        for (size_t less = by; less + 2 >= by; less--) { if (rest_fits(l, all[i].at, less)) best = all[i].at; if (!less) break; }
        if (by > 2 && rest_fits(l, all[i].at, 0)) best = all[i].at;
    }
    if (getenv("MEND")) fprintf(stderr, "from %zu at %zu: %zu states, best %d, run %d, most %zu at %zu, last %zu at %zu, tried %zu, %s\n", road.from, at, l->n, l->n ? all[0].score : 0, top_at(at), most.by, most.at, last.by, last.at, tried, best == l->n ? "none fits" : "fits");
    *over = --road.windows == 0 || !l->n || all[0].score < top_at(at + 1);
    free(all);
    if (best == l->n) return 0;
    u16 *way = malloc(2 * depth);
    if (!way) die("not enough memory");
    way_to(depth, (u32)best, way);
    write_run(out, "", way, depth, at, road.length);
    free(way);
    return 1;
}
#endif
