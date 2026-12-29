"""Select extra case splits at wrapping byte increments in candidate books.

The caller has already identified the affected RAM byte and a unique landing
row. Each sum is a sequence of (cell, weight table index) pairs. A cap is
(sum index, upper limit). A mask has one bit per possible byte value.

This is a work estimate. It only considers sums containing the changed cell.
It ignores relations and existing sum bounds, which can cause extra splits.
Keep the original cases, states, bounds and prices and check the entire result.
"""

from functools import lru_cache


FULL = (1 << 256) - 1


def _natural(n):
    if type(n) is not int or n < 0:
        raise ValueError("expected a nonnegative integer")
    return n


def _byte_mask(mask):
    if type(mask) is not int or not 0 < mask <= FULL:
        raise ValueError("expected a nonempty set of byte values")
    return mask


class IncrementCuts:
    """Reuse one table index and a bounded cache across a batch of listings."""

    def __init__(self, cell, sums, tables):
        self.cell = _natural(cell)
        self.sums = []
        indexed = {}
        for terms in sums:
            parts = tuple((_natural(c), _natural(t)) for c, t in terms)
            if all(c != cell for c, _ in parts):
                self.sums.append(())
                continue
            self.sums.append(parts)
            for _, index in parts:
                if index in indexed:
                    continue
                if index >= len(tables):
                    raise ValueError("unknown weight table")
                weights = tuple(map(_natural, tables[index]))
                if len(weights) != 256:
                    raise ValueError("expected 256 weights per table")
                indexed[index] = weights


        @lru_cache(maxsize=8192)
        def peak(index, mask):
            weights = indexed[index]
            return max(weights[i] for i in range(256) if mask >> i & 1)

        self.peak = peak

    def unresolved(self, masks, limits):
        """Return affected sum indices whose unary maxima exceed their caps.

        Missing masks allow every byte value. Wrapping and all other changes
        are local to this calculation. The caller's data stays unchanged.
        """
        result = []
        for index, cap in limits:
            if _natural(index) >= len(self.sums):
                raise ValueError("unknown sum")
            _natural(cap)
            total = 0
            for cell, table in self.sums[index]:
                mask = _byte_mask(masks.get(cell, FULL))
                if cell == self.cell:
                    mask = (mask << 1 & FULL) | (mask >> 255)
                total += self.peak(table, mask)
            if total > cap:
                result.append(index)
        return tuple(result)
