#ifndef LIFT_VSA_CPU6502_H
#define LIFT_VSA_CPU6502_H

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

/*
 * Official NMOS 6502 (Ricoh 2A03) instruction tables.
 * Reference: https://www.nesdev.org/wiki/Instruction_reference
 * Reference: https://www.nesdev.org/6502_cpu.txt
 * Binary-mode ADC/SBC only (2A03 has no BCD mode).
 */

enum {
    FLAG_C = 0x01,
    FLAG_Z = 0x02,
    FLAG_I = 0x04,
    FLAG_D = 0x08,
    FLAG_B = 0x10,
    FLAG_U = 0x20,
    FLAG_V = 0x40,
    FLAG_N = 0x80
};

#include "../../kit/cpu6502.h"  /* AddrMode, OpKind and the table */

typedef struct {
    OpKind   op;
    AddrMode mode;
    uint8_t  len;
    const char *name;
} InstrInfo;

static inline uint8_t mode_len(AddrMode m) {
    switch (m) {
        case AM_IMP: case AM_ACC: case AM_RTS: case AM_RTI: case AM_BRK:
            return 1;
        case AM_IMM: case AM_ZP: case AM_ZPX: case AM_ZPY:
        case AM_IZX: case AM_IZY: case AM_REL:
            return 2;
        case AM_ABS: case AM_ABX: case AM_ABY:
        case AM_JMP_ABS: case AM_JMP_IND: case AM_JSR:
            return 3;
        default:
            return 1;
    }
}

#define INSTR_ROW(code, name, mode, len, cycles, cross, access, tail, official) \
    [code] = {(official) ? OP_##name : OP_ILL, (official) ? AM_##mode : AM_ILL, (official) ? (len) : 0, (official) ? #name : NULL},
static const InstrInfo CPU6502_TABLE[256] = {KIT_OPS(INSTR_ROW)};
#undef INSTR_ROW

static inline bool cpu6502_is_official(uint8_t opcode) {
    return CPU6502_TABLE[opcode].op != OP_ILL;
}

static inline uint8_t cpu6502_norm_p(uint8_t p) {
    return (uint8_t)((p | FLAG_U) & (uint8_t)~FLAG_B);
}

#endif /* LIFT_VSA_CPU6502_H */
