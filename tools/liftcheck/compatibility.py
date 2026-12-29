#!/usr/bin/env python3
"""Search compact proof entries by their projected byte masks.

A surviving row is a lead for the writer. The checker must still establish
every link, including the joint constraints, timing and prices.
"""
import argparse
from collections import defaultdict, namedtuple
import csv
from functools import lru_cache
import mmap
from pathlib import Path
import struct
import sys

if __package__:
    from . import bookstats, fold, frontier
else:
    import bookstats
    import fold
    import frontier


FULL = (1 << 256) - 1
# Optional extra columns in the screen only. These are offsets into the
# compact state header, never byte addresses in a certificate.
FLAG_OFFSETS = (13, 14, 15, 16, 17, 22)
FLAG_BASE = 2051
Row = namedtuple("Row", "pc cells")
Projection = namedtuple("Projection", "defaults rows")
Result = namedtuple("Result", "eligible winners distance cells")


@lru_cache(maxsize=8192)
def known(value, mask):
    """Set of all bytes consistent with the known bits."""
    if value & ~mask:
        raise ValueError("byte value outside the known bits")
    if mask == 255:
        return 1 << value
    return sum(1 << b for b in range(256) if (b ^ value) & mask == 0)


class Domains:
    def __init__(self, reader, flags=False):
        self.reader = reader
        self.sets = {}
        kinds = struct.unpack_from("<2048I", reader.data, reader.kinds_at)
        self.defaults = tuple(self.lookup(i) for i in kinds) + (FULL,) * 3
        self.flags = flags
        if flags:
            self.defaults += (3,) * len(FLAG_OFFSETS)
        self.empty = {i for i, bits in enumerate(self.defaults) if not bits}

    def lookup(self, index):
        if index >= self.reader.set_count:
            raise ValueError("set index outside the compact book")
        if index not in self.sets:
            start = self.reader.sets_at + 32 * index
            self.sets[index] = int.from_bytes(self.reader.data[start:start + 32], "little")
        return self.sets[index]

    def project(self, row):
        state = row.state
        if state[12] not in (0, 1):
            raise ValueError("invalid PC flag")
        pc = int.from_bytes(state[10:12], "little") if state[12] else None
        masks = {}
        for cell, (value, mask) in row.ram.items():
            # Exact RAM replaces the file-wide kind. Partial bits refine it.
            bits = known(value, mask)
            masks[cell] = bits if mask == 255 else bits & self.defaults[cell]
        for pos in range(3):
            masks[2048 + pos] = known(state[2 * pos], state[2 * pos + 1])
        for cell, index in row.sets:
            if cell > 2050:
                raise ValueError("invalid cell in selected row")
            masks[cell] = masks.get(cell, self.defaults[cell]) & self.lookup(index)
        if self.flags:
            for cell, offset in enumerate(FLAG_OFFSETS, FLAG_BASE):
                flag = state[offset]
                if flag > 2:
                    raise ValueError("invalid three-valued state flag")
                # False, true or either. A source allowing both can go
                # only to a receiver allowing both.
                masks[cell] = (1, 2, 3)[flag]
        cells = {c: v for c, v in masks.items() if v != self.defaults[c]}
        if not all(cells.values()) or self.empty - cells.keys():
            raise ValueError("empty byte mask in selected row")
        return Row(pc, cells)


def extract(data, wanted, flags=False):
    """Read only declarations. A negative exit selects the entry itself."""
    reader = bookstats.Reader(data)
    version, _, pairs, sides = reader.tables()
    if sides != 1:
        raise ValueError("expected one side in the compact book")
    domains = Domains(reader, flags)
    count = reader.book(pairs)
    if not wanted or any(k < 0 or k >= count or x < -1 for k, x in wanted):
        raise ValueError("empty selection or contract outside the book")
    by_contract = defaultdict(set)
    for k, x in wanted:
        by_contract[k].add(x)
    rows = {}
    entry = fold.START
    summed = version == 7
    for k in range(max(by_contract) + 1):
        entry = fold.decode(reader, entry, summed)
        reader.writes()
        exits = reader.number()
        selected = by_contract.get(k, ())
        if -1 in selected:
            rows[k, -1] = domains.project(entry)
        through = max(selected, default=-1)
        if through >= exits:
            raise ValueError("missing exit in contract %d" % k)
        current = entry
        for i in range(through + 1):
            current = fold.decode(reader, current, summed)
            if i in selected:
                rows[k, i] = domains.project(current)
        for _ in range(through + 1, exits):
            reader.row(summed)
    return Projection(domains.defaults, rows)


def _finish_sum(planes, pending):
    """Combine the two bitsets at each weight with a single carry pass."""
    carry = 0
    for i, b in enumerate(pending):
        if not b and not carry:
            continue
        a = planes[i]
        if b and carry:
            pair = a ^ b
            planes[i] = pair ^ carry
            carry = (a & b) | (pair & carry)
        else:
            other = b or carry
            planes[i] = a ^ other
            carry = a & other
    if carry:
        planes.append(carry)
    return planes


def distances(weighted, initial=()):
    """Add weighted failures to an optional shared sum, leaving that sum intact."""
    planes = list(initial)
    pending = [0] * len(planes)
    for mask, count in weighted:
        if mask < 0 or count < 0:
            raise ValueError("expected a nonnegative conflict mask and weight")
        while count:
            i = (count & -count).bit_length() - 1
            count &= count - 1
            bits = mask
            while bits:
                while i >= len(planes):
                    planes.append(0)
                    pending.append(0)
                if not planes[i]:
                    planes[i] = bits
                    break
                if not pending[i]:
                    pending[i] = bits
                    break
                # Carry-save addition on independent receiver bits. Only a third
                # contribution at this weight needs to generate a carry.
                a, b = planes[i], pending[i]
                pair = a ^ b
                planes[i] = pair ^ bits
                bits = (a & b) | (pair & bits)
                pending[i] = 0
                i += 1
    return _finish_sum(planes, pending)


def minimum(planes, eligible):
    if not eligible:
        return None, 0
    # Among the remaining receivers, prefer a zero at each bit if possible.
    distance = 0
    for i in reversed(range(len(planes))):
        # Subtract the intersection with XOR so even very wide masks stay unsigned.
        ones = eligible & planes[i]
        if ones == eligible:
            distance |= 1 << i
        elif ones:
            eligible ^= ones
    return distance, eligible


def closest(failures, eligible):
    """Add failures for all receivers in parallel, one binary digit per bitset."""
    return minimum(distances((mask, 1) for mask in failures), eligible)


class Index:
    """Group equal destination masks per cell and reuse repeated queries."""

    def __init__(self, target, keys, first=()):
        self.defaults = target.defaults
        self.first = tuple(dict.fromkeys(first))
        if any(c < 0 or c >= len(self.defaults) for c in self.first):
            raise ValueError("priority cell outside the projection")
        self.columns = defaultdict(dict)
        self.pcs = defaultdict(int)
        self.all = (1 << len(keys)) - 1
        for i, key in enumerate(keys):
            bit = 1 << i
            row = target.rows[key]
            self.pcs[row.pc] |= bit
            for cell, mask in row.cells.items():
                # typed_gate::byte_ok always checks the destination table.
                # Even an exact receiving byte must fit the file-wide kind.
                mask &= self.defaults[cell]
                col = self.columns[cell]
                col[mask] = col.get(mask, 0) | bit
        for c, col in self.columns.items():
            # The groups are disjoint. Missing entries take the target default.
            rest = self.all ^ sum(col.values())
            if rest:
                default = self.defaults[c]
                col[default] = col.get(default, 0) | rest
        self.conflicts = lru_cache(maxsize=8192)(self._conflicts)

    def _conflicts(self, c, bits):
        if c not in self.columns:
            return self.all if bits & ~self.defaults[c] else 0
        return sum(group for allowed, group in self.columns[c].items() if bits & ~allowed)

    def comparisons(self, source, keys):
        # Different file-wide kinds can conflict even on cells absent from both
        # sparse rows. Source overrides can also widen a normally narrow kind.
        if len(source.defaults) != len(self.defaults):
            raise ValueError("projection widths disagree")
        cells = self.columns.keys() | {c for c, bits in enumerate(source.defaults)
                                      if bits & ~self.defaults[c]}
        for key in keys:
            row = source.rows[key]
            eligible = self.pcs[None] | self.pcs.get(row.pc, 0)
            yield eligible, self.failures(row, source.defaults, cells)

    def failures(self, row, defaults, cells):
        # Test the short list before building the full per-row set.
        # Exact-only callers stop consuming as soon as no receiver fits.
        for c in self.first:
            bad = self.conflicts(c, row.cells.get(c, defaults[c]))
            if bad:
                yield c, bad
        rest = cells | row.cells.keys()
        rest.difference_update(self.first)
        for c in rest:
            bad = self.conflicts(c, row.cells.get(c, defaults[c]))
            if bad:
                yield c, bad

    def compare(self, source, keys, nearest):
        for eligible, failures in self.comparisons(source, keys):
            if not eligible:
                yield Result(0, 0, None, ())
                continue
            yield self.match(eligible, failures, nearest)

    def match(self, eligible, conflicts, nearest):
        winners = eligible
        failures = {}
        for c, bad in conflicts:
            winners &= ~bad
            if nearest:
                failures[c] = bad
            elif not winners:
                return Result(eligible, 0, None, ())
        if winners:
            return Result(eligible, winners, 0, ())
        distance, winners = closest(failures.values(), eligible)
        first = winners & -winners
        missing = tuple(sorted(c for c, bad in failures.items() if bad & first))
        return Result(eligible, winners, distance, missing)


def selection(path):
    chosen = {}
    for row in frontier.records(path.read_bytes(), ("label", "contract")):
        label = frontier.number(row["label"])
        if label in chosen:
            raise ValueError("duplicate label in selection")
        index = frontier.number(row["exit"]) if row.get("exit") else -1
        chosen[label] = frontier.number(row["contract"]), index
    if not chosen:
        raise ValueError("empty row selection")
    return chosen


def load(path, keys, flags=False):
    with path.open("rb") as stream:
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            return extract(data, set(keys), flags)


def positions(bits):
    while bits:
        bit = bits & -bits
        yield bit.bit_length() - 1
        bits -= bit


def prepare(args):
    queries = selection(args.queries)
    receivers = selection(args.receivers)
    if any(x != -1 for k, x in receivers.values()):
        raise ValueError("receivers must be contract entries")
    flags = getattr(args, "flags", False)
    other = args.into or args.book
    if args.book.samefile(other):
        source = target = load(args.book, set(queries.values()) | set(receivers.values()), flags)
    else:
        source = load(args.book, queries.values(), flags)
        target = load(other, receivers.values(), flags)
    index = Index(target, receivers.values(), getattr(args, "first", ()))
    return queries, receivers, source, index


def run(args):
    queries, receivers, source, index = prepare(args)
    labels = list(receivers)
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(["label", "eligible", "matches", "first", "distance", "cells", "receivers"])
    for label, hit in zip(queries, index.compare(source, queries.values(), args.nearest)):
        first = next(positions(hit.winners), None)
        compatible = hit.winners if hit.distance == 0 else 0
        chosen = ",".join(str(labels[i]) for i in positions(compatible)) if args.list else ""
        writer.writerow([label, bin(hit.eligible).count("1"), bin(compatible).count("1"),
                         labels[first] if first is not None else "", hit.distance,
                         ",".join(str(c) for c in hit.cells), chosen])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("book", type=Path, help="compact single-side RLTJ query book")
    parser.add_argument("queries", type=Path, help="TSV of label, contract and optional exit")
    parser.add_argument("receivers", type=Path, help="TSV of label and contract")
    parser.add_argument("--into", type=Path, help="receiver book, defaulting to the query book")
    parser.add_argument("--flags", action="store_true",
                        help="include columns 2051..2056 for NMI enable, vblank, "
                             "NMI pending, inhibit, strobe and DMC active")
    parser.add_argument("--first", action="append", type=lambda x: int(x, 0), default=[],
                        help="test this column first to reject mismatches early (repeatable)")
    parser.add_argument("--nearest", action="store_true",
                        help="also find the fewest failing cells when there is no match")
    parser.add_argument("--list", action="store_true", help="list every matching receiver")
    try:
        run(parser.parse_args())
    except (OSError, ValueError, csv.Error, struct.error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
