/* The two kernels of the search. route.py puts spec.h, machine.h, goal.h and layer.h in place. */
#include "machine.h"
#include "layer.h"

__kernel void expand_all(__global const RtRom *rom, __global const RtState *states, __global const u16 *pads, u32 n,
                         __global Child *out) {
    const size_t i = get_global_id(0);
    RtState mid, s;
    expand(rom, states + i, &mid, &s, pads, n, out + (i - get_global_offset(0)) * n);
}

/* picks: the parent, and the number of its input */
__kernel void follow_all(__global const RtRom *rom, __global const RtState *states, __global const u16 *pads,
                         __global const uint2 *picks, __global RtState *out) {
    const size_t i = get_global_id(0);
    RtState s = states[picks[i].x];
    follow(rom, &s, pads[picks[i].y]);
    out[i] = s;
}
