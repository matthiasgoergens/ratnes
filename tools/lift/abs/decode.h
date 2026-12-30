#ifndef LIFT_ABS_DECODE_H
#define LIFT_ABS_DECODE_H

#include <stdint.h>

/*
 * The official 151 NMOS 6502 (Ricoh 2A03) opcodes.
 * Matches crates/cpu/specs/Instructions.antt.
 * Reference: https://www.nesdev.org/wiki/Instruction_reference
 * Reference: https://www.nesdev.org/obelisk-6502-guide/reference.html
 */

#include "../../kit/cpu6502.h"  /* AddrMode, OpKind and the table */

typedef struct {
    uint8_t op;
    uint8_t mode;
} DecodedOp;

#define DECODE_ROW(code, name, mode, len, cycles, cross, access, tail, official) \
    {(official) ? OP_##name : OP_ILL, (official) ? AM_##mode : AM_ILL},
static const DecodedOp DECODE_TABLE[256] = {KIT_OPS(DECODE_ROW)};
#undef DECODE_ROW

#endif /* LIFT_ABS_DECODE_H */
