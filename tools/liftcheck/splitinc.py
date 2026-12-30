#!/usr/bin/env python3
"""Plan case splits for a known wrapping RAM increment in a compact v7 book.

The caller supplies the instruction address, fallthrough address and RAM cell.
Only a row with no split and no call at that instruction may change. When the
carry bit identifies a single landing row, use its affected sum bounds to
avoid unnecessary splits. Otherwise ask for all byte cases. No assumption is
added to any row. The result still needs a full liftcheck replay.
"""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import struct
import tempfile

if __package__:
    from . import cofactor, fold, sumcuts
else:
    import cofactor
    import fold
    import sumcuts


def at(row, pc):
    return row.state[12] == 1 and cofactor.pc(row) == pc


def terms(reader, pairs, cell):
    r = fold.Reader(reader.data)
    r.pos = reader.kinds_at + 8192 + 2 + 8 * pairs
    weights = [struct.unpack_from("<256I", r.data, r.skip(1024)) for _ in range(r.word())]
    sums = []
    for _ in range(r.word()):
        items = [struct.unpack_from("<HI", r.data, r.skip(6)) for _ in range(r.short())]
        sums.append(items)
    if r.pos + 2 != reader.pos:
        raise ValueError("bad sum directory")
    return sumcuts.IncrementCuts(cell, sums, weights)


def need(row, landings, table, plan, kinds):
    # INC preserves carry. P is stored as a value and a known-bit mask.
    value, known = row.state[8:10]
    matches = [s for s in landings if not (s.state[8] ^ value) & s.state[9] & known & 1]
    if len(matches) != 1:
        return True
    limits = matches[0].limits
    masks = {}
    for q, cap in limits:
        if not 0 <= q < len(plan.sums):
            raise ValueError("unknown sum")
        for cell, _ in plan.sums[q]:
            if cell >= 2048 or cell in masks:
                continue
            key = kinds[cell]
            if key >= len(table.sets):
                raise ValueError("unknown table set")
            masks[cell] = table.values(row, cell) & table.sets[key]
    return bool(plan.unresolved(masks, limits))


def scan(r, head, count, end, pc, next_pc):
    sites = []
    landings = []
    existing = 0
    row = head
    for _ in range(count):
        row = fold.decode(r, row, True)
        call = r.number()
        start = r.pos
        n = r.number()
        if at(row, pc) and not call:
            if n:
                existing += 1
            else:
                sites.append((start, r.pos, row))
        if at(row, next_pc):
            landings.append(row)
        for _ in range(n):
            r.number()
    if r.pos != end:
        raise ValueError("listing size mismatch")
    return sites, landings, existing


def rewrite(data, out, pc, next_pc, cell, entry=()):
    if not 0 <= cell < 2048:
        raise ValueError("expected a RAM cell")
    if pc == next_pc or not all(0 <= p < 65536 for p in (pc, next_pc, *entry)):
        raise ValueError("expected distinct instruction addresses in 0..65535")
    first = fold.Reader(data)
    version, scale, pairs, sides = first.tables()
    if version != 7 or sides != 1 or not scale:
        raise ValueError("expected a one-sided compact version 7 book")
    table = cofactor.Tables(first)
    kinds = struct.unpack_from("<2048I", data, first.kinds_at)
    plan = terms(first, pairs, cell)
    reader = fold.Reader(data)
    reader.header()
    copy_from = 0
    split = fold.number(1) + fold.number(cell)
    seen = existing = changed = 0
    for head in cofactor.entries(first, True, pairs):
        count, length = reader.word(), reader.word()
        start = reader.pos
        if count * 3 > length or start + length > len(data):
            raise ValueError("invalid listing length")
        if entry and not any(at(head, p) for p in entry):
            reader.skip(length)
            continue
        sites, dest, old = scan(reader, head, count, start + length, pc, next_pc)
        existing += old
        seen += len(sites)
        patches = [(i, j) for i, j, row in sites if need(row, dest, table, plan, kinds)]
        if not patches:
            continue
        size = length + sum(len(split) - (j - i) for i, j in patches)
        if not 0 <= size <= fold.U32:
            raise ValueError("new listing length outside 32 bits")
        cofactor.copy_range(data, out, copy_from, start - 4)
        out.write(struct.pack("<I", size))
        copy_from = start
        for i, j in patches:
            cofactor.copy_range(data, out, copy_from, i)
            out.write(split)
            copy_from = j
        changed += len(patches)
    if reader.pos != len(data):
        raise ValueError("trailing bytes")
    cofactor.copy_range(data, out, copy_from, reader.pos)
    return dict(existing=existing, candidates=seen, splits=changed, unchanged=seen - changed)


def run(args):
    with args.book.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if hashlib.sha256(data).hexdigest() != args.expect:
            raise ValueError("unexpected input digest")
        # Validate the complete candidate before creating its public name.
        # Network filesystems can take minutes to create a hard link.
        with tempfile.TemporaryFile(dir=args.output.parent) as out:
            summary = rewrite(data, out, args.pc, args.next_pc, args.cell, args.entry_pc)
            out.seek(0)
            h = hashlib.sha256()
            dest = args.output.open("xb")
            try:
                with dest:
                    for block in iter(lambda: out.read(1 << 20), b""):
                        dest.write(block)
                        h.update(block)
            except BaseException:
                args.output.unlink(missing_ok=True)
                raise
    summary.update(input_sha256=args.expect, candidate_sha256=h.hexdigest(), requires_replay=True)
    print(json.dumps(summary, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("book", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--expect", required=True)
    parser.add_argument("--pc", type=fold.integer, required=True)
    parser.add_argument("--next-pc", type=fold.integer, required=True)
    parser.add_argument("--cell", type=fold.integer, required=True)
    parser.add_argument("--entry-pc", type=fold.integer, action="append", default=[])
    try:
        run(parser.parse_args())
    except (ValueError, OSError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
