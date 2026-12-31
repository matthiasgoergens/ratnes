/*
 * learn: which bytes tell how a state of a search will do? For `niche = learn` in route.py.
 *
 *   learn TOLD BYTES
 *
 * TOLD is what beam.c writes with --tell, for BYTES bytes of memory in each state. A state's standing is its score, less the best score
 * of its layer. Its target is how the standing of its best descendant differs from its own, AHEAD layers later or in the layer in which
 * the last of them was dropped. A search gives one for each state that it keeps, and plays no frame more for it.
 *
 * Small regression trees, one after another, each for what those before have left over, tell the target from the bytes: gradient
 * boosting (Friedman 2001, https://doi.org/10.1214/aos/1013203451). A beam only compares states of one layer. So the mean
 * of each layer is taken away from what is left, before each tree. Then a byte that all states of a layer share, such as a counter of
 * frames, explains nothing by itself. Below a cut by another byte it may get a little by chance.
 *
 * Do the trees know anything? For that they are first made without every fifth stretch of layers, and tried on it. The AHEAD layers before
 * and after it are left out as well, because their targets look at the same descendants. Then they are made again, from all layers.
 *
 * Output, one line each: "usual N", the progress of a good layer in units of the score. "holds N", how much of what is held out the trees
 * explain, in thousandths, 0 or less if nothing. Then for each byte its number in TOLD and its part, in thousandths, of what the trees
 * explain, the largest first. The numbers are whole or come from +, *, / alone, so every computer finds the same ones, if the
 * compiler doesn't join steps (-ffp-contract=off).
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef unsigned char u8;
typedef unsigned u32;
enum { AHEAD = 32, TREES = 40, DEPTH = 4, LEAST = 200 /* states in a leaf */, FEW = 50 /* so many states more, of no change, in every leaf */,
       STRETCH = 48, MOST = 64 /* bytes */, LAYERS = 1 << 20, NONE = -2147483647 - 1 };
#define SLOWLY 0.2 /* how much of a leaf's mean a tree takes */

/* A layer: its winners, their parents in the layer before, their scores and bytes; and the best child of each of its states' parents. */
typedef struct { u32 n, before; int *parent, *score, *child, top; u8 *byte; } Layer;
static Layer *layer;
static u32 layers, bytes;

/* All states that have a target. */
static u8 *x;
static int *y, *of, *held;     /* the target, the number of the layer, is that held out (1), or too near to one that is (2)? */
static double *said, *left;    /* what the trees say so far; what they leave over */
static u32 n, groups;
static double worth[MOST];

static void die(const char *what) { fprintf(stderr, "learn: %s\n", what); exit(2); }
static void *room(size_t size) { void *p = calloc(size ? size : 1, 1); if (!p) die("not enough memory"); return p; }

static void take_in(const char *path) {
    FILE *f = fopen(path, "rb");
    u32 head[2];
    if (!f) die("cannot read the file");
    layer = room(LAYERS * sizeof *layer);
    while (layers < LAYERS && fread(head, 4, 2, f) == 2) {
        Layer *l = &layer[layers++];
        l->before = head[0]; l->n = head[1]; l->top = NONE;
        l->child = room(4u * l->before); l->parent = room(4u * l->n); l->score = room(4u * l->n); l->byte = room((size_t)l->n * bytes);
        int ok = fread(l->child, 4, l->before, f) == l->before;
        for (u32 i = 0; i < l->n && ok; i++) {
            int row[2];
            ok = fread(row, 4, 2, f) == 2 && fread(l->byte + (size_t)i * bytes, 1, bytes, f) == bytes && (u32)row[0] < l->before;
            l->parent[i] = row[0]; l->score[i] = row[1];
            if (row[1] > l->top) l->top = row[1];
        }
        if (!ok) die("the file is cut short");
    }
    fclose(f);
}
static int up(const void *a, const void *b) { const int x_ = *(const int *)a, y_ = *(const int *)b; return x_ < y_ ? -1 : x_ > y_; }
/* The progress of a layer that a quarter of all stretches of 16 layers exceed. At least 1. */
static int usual(void) {
    int *gain = room(4u * layers), k = 0;
    for (u32 l = 0; l + 16u < layers; l++) if (layer[l].n && layer[l + 16u].n) gain[k++] = layer[l + 16u].top - layer[l].top;
    qsort(gain, (size_t)k, 4, up);
    const int v = k ? (gain[k * 3 / 4] + 8) / 16 : 1;
    free(gain);
    return v < 1 ? 1 : v;
}
/* The standing of each state's best descendant after so many steps. One whose children were all dropped keeps what the best of them had. */
static int **standings(void) {
    int **s = room(layers * sizeof *s);
    for (u32 l = 0; l < layers; l++) {
        s[l] = room(4u * layer[l].n);
        for (u32 i = 0; i < layer[l].n; i++) s[l][i] = layer[l].score[i] - layer[l].top;
    }
    for (u32 h = 0; h < AHEAD; h++) for (u32 l = 0; l + 1u < layers; l++) {
        const Layer *next = &layer[l + 1u];
        int *v = s[l];
        for (u32 i = 0; i < layer[l].n; i++) v[i] = NONE;
        for (u32 i = 0; i < next->n; i++) if (s[l + 1u][i] > v[next->parent[i]]) v[next->parent[i]] = s[l + 1u][i];
        for (u32 i = 0; i < layer[l].n; i++) if (v[i] == NONE) v[i] = next->child[i] == NONE || !next->n ? -(1 << 30) : next->child[i] - next->top;
    }
    return s;
}
/* The targets of all layers but the last ones. The largest fiftieth of them counts as no larger than the others: a state that has died is
 * one of them, and one that passes a stage. */
static int is_held(u32 l) { return l / STRETCH % 5u == 2u; }
static void targets(void) {
    int **s = standings();
    u32 all = 0;
    for (u32 l = 0; l + AHEAD < layers; l++) all += layer[l].n;
    x = room((size_t)all * bytes); y = room(4u * all); of = room(4u * all); held = room(4u * all); said = room(8u * all); left = room(8u * all);
    for (u32 l = 0; l + AHEAD < layers; l++) {
        const Layer *a = &layer[l];
        if (a->n < 8u) continue;
        for (u32 i = 0; i < a->n; i++, n++) {
            y[n] = s[l][i] - (a->score[i] - a->top); of[n] = (int)groups; held[n] = is_held(l) ? 1 : is_held(l + AHEAD) || (l >= AHEAD && is_held(l - AHEAD)) ? 2 : 0;
            memcpy(x + (size_t)n * bytes, a->byte + (size_t)i * bytes, bytes);
        }
        groups++;
    }
    int *size = room(4u * n);
    for (u32 i = 0; i < n; i++) size[i] = abs(y[i]);
    qsort(size, n, 4, up);
    const int most = n && size[n - 1u - n / 50u] > 1 ? size[n - 1u - n / 50u] : 1;
    for (u32 i = 0; i < n; i++) y[i] = y[i] < -most ? -most : y[i] > most ? most : y[i];
    free(size);
}
/* What the trees leave over, less each layer's mean. */
static void leave_over(void) {
    double *sum = room(8u * groups);
    u32 *count = room(4u * groups);
    for (u32 i = 0; i < n; i++) { sum[of[i]] += y[i] - said[i]; count[of[i]]++; }
    for (u32 i = 0; i < n; i++) left[i] = y[i] - said[i] - sum[of[i]] / count[of[i]];
    free(sum); free(count);
}

/* A cut of some states in two: those whose byte is below `at`, and the others. Bytes also count as signed: then bit 7 is turned. */
typedef struct { int byte, flip, at; double gain; } Cut;
static Cut best_cut(const u32 *who, u32 m, double sum) {
    static double h[MOST][256];
    static u32 c[MOST][256];
    Cut best = {-1, 0, 0, 1e-6 * m};
    memset(h, 0, sizeof h); memset(c, 0, sizeof c);
    for (u32 k = 0; k < m; k++) {
        const u8 *b = x + (size_t)who[k] * bytes;
        const double v = left[who[k]];
        for (u32 j = 0; j < bytes; j++) { h[j][b[j]] += v; c[j][b[j]]++; }
    }
    const double base = sum * sum / (m + FEW);
    for (u32 j = 0; j < bytes; j++) for (int flip = 0; flip < 256; flip += 128) {
        double a = 0;
        u32 k = 0;
        for (int t = 1; t < 256; t++) {
            a += h[j][(t - 1) ^ flip]; k += c[j][(t - 1) ^ flip];
            if (k < LEAST || m - k < LEAST) continue;
            const double gain = a * a / (k + FEW) + (sum - a) * (sum - a) / (m - k + FEW) - base;
            if (gain > best.gain * 1.0001) best = (Cut){(int)j, flip, t, gain}; /* the first of equal ones */
        }
    }
    return best;
}
/* One tree: `who` are the states that it learns from, `rest` those that are held out. Both get what it says of them. */
static void grow(u32 *who, u32 m, u32 *rest, u32 r, int depth) {
    double sum = 0;
    for (u32 k = 0; k < m; k++) sum += left[who[k]];
    Cut cut = {-1, 0, 0, 0};
    if (depth && m >= 2 * LEAST) cut = best_cut(who, m, sum);
    if (cut.byte < 0) {
        const double v = SLOWLY * sum / (m + FEW);
        for (u32 k = 0; k < m; k++) said[who[k]] += v;
        for (u32 k = 0; k < r; k++) said[rest[k]] += v;
        return;
    }
    worth[cut.byte] += cut.gain;
    u32 *part[2] = {who, rest}, size[2] = {m, r}, low[2], *other = room(4u * (m > r ? m : r));
    for (int p = 0; p < 2; p++) { /* those below the cut come first; the order stays as it was */
        u32 a = 0, b = 0;
        for (u32 k = 0; k < size[p]; k++) {
            const u32 i = part[p][k];
            if ((x[(size_t)i * bytes + (u32)cut.byte] ^ cut.flip) < cut.at) part[p][a++] = i; else other[b++] = i;
        }
        memcpy(part[p] + a, other, 4u * b);
        low[p] = a;
    }
    free(other);
    grow(who, low[0], rest, low[1], depth - 1);
    grow(who + low[0], m - low[0], rest + low[1], r - low[1], depth - 1);
}
static double squares(int which) {
    double s = 0;
    for (u32 i = 0; i < n; i++) if (held[i] == which) s += left[i] * left[i];
    return s;
}

/* All trees, from the states of the layers that aren't held out, or from all. */
static void learn(int from_all) {
    u32 *who = room(4u * n), *rest = room(4u * n);
    memset(said, 0, 8u * n); memset(worth, 0, sizeof worth);
    leave_over();
    for (u32 t = 0; t < TREES; t++) {
        u32 m = 0, r = 0;
        for (u32 i = 0; i < n; i++) if (held[i] && !from_all) rest[r++] = i; else who[m++] = i;
        grow(who, m, rest, r, DEPTH);
        leave_over();
    }
    free(who); free(rest);
}

int main(int argc, char **argv) {
    if (argc != 3 || (bytes = (u32)atoi(argv[2])) < 1u || bytes > MOST) die("usage: see learn.c");
    take_in(argv[1]);
    targets();
    leave_over();
    const double before = squares(1);
    learn(0);
    const double after = squares(1);
    learn(1);
    double all = 0;
    for (u32 j = 0; j < bytes; j++) all += worth[j];
    printf("usual %d\nholds %d\n", usual(), before > 0 && all > 0 ? (int)floor(1000 * (1 - after / before)) : 0);
    for (u32 k = 0; k < bytes; k++) {
        u32 b = 0;
        for (u32 j = 1; j < bytes; j++) if (worth[j] > worth[b]) b = j;
        if (worth[b] <= 0) break;
        printf("%u %d\n", b, (int)(1000 * worth[b] / all));
        worth[b] = 0;
    }
    return 0;
}
