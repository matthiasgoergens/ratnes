/* The kernels of the search. route.py puts spec.h, machine.h, goal.h and layer.h in place. */
#include "machine.h"
#include "layer.h"

/* Two things in one kernel, so that there is one copy of the machine to compile. With again = 0: the children of every
 * state. With again = 1: only the child picks[i] = (the parent, the number of its input), and its state goes to next. */
__kernel void play_all(__global const RtRom *rom, __global const RtState *states, __global const u16 *pads, u32 n,
                       __global Child *out, u32 again, __global const uint2 *picks, __global RtState *next) {
    const size_t i = get_global_id(0);
    RtState mid, s;
    size_t from = i;
    if (again) { from = picks[i].x; pads += picks[i].y; n = 1; out = 0; } else { out += i * n; next = 0; }
    expand(rom, states + from, &mid, &s, pads, n, out, next ? next + i : 0);
}

#include "choose.cl"
