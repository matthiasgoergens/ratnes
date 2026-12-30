"""6502 opcodes, from tools/kit/cpu.py, and effective-address helpers (stdlib only)."""
from __future__ import annotations

from typing import NamedTuple, Optional, Tuple

from tools.kit import cpu


class OpcodeInfo(NamedTuple):
    mnemonic: str
    mode: str
    length: int
    reads: bool
    writes: bool
    rmw: bool
    is_branch: bool


# The names that this tool has for opcodes that others call JAM, SBX and TAS.
_NAMES = {"JAM": "KIL", "SBX": "AXS", "TAS": "SHS"}
OPCODES: Tuple[OpcodeInfo, ...] = tuple(
    OpcodeInfo(_NAMES.get(op.name, op.name), op.mode, op.length, op.access in ("r", "m"), op.access in ("w", "m"), op.access == "m", op.mode == "rel")
    for op in cpu.OPS
)

# Stack-pull instructions also read from the bus ($0100+SP).
STACK_PULL_OPS = {"PLA", "PLP", "RTS", "RTI"}


def format_insn(ops: Tuple[int, ...], pc: int) -> str:
    if not ops:
        return "?"
    info, op = OPCODES[ops[0]], cpu.OPS[ops[0]]
    rest = (tuple(ops[1:]) + (0, 0))[:2]
    return cpu.text(info.mnemonic, op.mode, cpu.operand(op, pc, rest))


def effective_addr(
    ops: Tuple[int, ...],
    x: int,
    y: int,
    sp: int = 0xFD,
    ind_addr: Optional[int] = None,
) -> Optional[int]:
    """Compute effective bus address when determinable from opcode bytes + registers."""
    if not ops:
        return None
    info = OPCODES[ops[0]]
    mode = info.mode
    b1 = ops[1] if len(ops) > 1 else 0
    b2 = ops[2] if len(ops) > 2 else 0
    word = b1 | (b2 << 8)
    if mode == "zp":
        return b1
    if mode == "zpx":
        return (b1 + x) & 0xFF
    if mode == "zpy":
        return (b1 + y) & 0xFF
    if mode == "abs":
        return word
    if mode == "abx":
        return (word + x) & 0xFFFF
    if mode == "aby":
        return (word + y) & 0xFFFF
    if mode in ("izx", "izy", "ind"):
        return ind_addr
    if info.mnemonic in ("PLA", "PLP"):
        return 0x0100 | ((sp + 1) & 0xFF)
    return None


def classify_bus_region(addr: Optional[int]) -> str:
    """Return a concise hardware label for a CPU bus address."""
    if addr is None:
        return "unknown"
    addr &= 0xFFFF
    if addr < 0x2000:
        return "RAM"
    if addr < 0x4000:
        reg = 0x2000 | (addr & 0x07)
        names = {
            0x2000: "PPUCTRL($2000)",
            0x2001: "PPUMASK($2001)",
            0x2002: "PPUSTATUS($2002)",
            0x2003: "OAMADDR($2003)",
            0x2004: "OAMDATA($2004)",
            0x2005: "PPUSCROLL($2005)",
            0x2006: "PPUADDR($2006)",
            0x2007: "PPUDATA($2007)",
        }
        return names[reg] if addr == reg else f"{names[reg]} mirror"
    if addr == 0x4014:
        return "OAMDMA($4014)"
    if addr == 0x4015:
        return "APU_STATUS($4015)"
    if addr == 0x4016:
        return "JOY1($4016)"
    if addr == 0x4017:
        return "JOY2($4017)"
    if addr < 0x4020:
        return f"APU/IO(${addr:04X})"
    if addr < 0x6000:
        return f"open-bus/exp(${addr:04X})"
    if addr < 0x8000:
        return f"cart-RAM(${addr:04X})"
    return f"PRG-ROM(${addr:04X})"


def read_result_value(
    mnemonic: str,
    before_a: int,
    before_x: int,
    before_y: int,
    after_a: int,
    after_x: int,
    after_y: int,
) -> Optional[int]:
    """Infer the byte read from the bus for pure load instructions."""
    if mnemonic == "LDA":
        return after_a
    if mnemonic == "LDX":
        return after_x
    if mnemonic == "LDY":
        return after_y
    if mnemonic == "LAX":
        return after_a
    return None
