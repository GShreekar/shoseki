from typing import Optional


class SalesEstimator:
    """Estimates sales for a given rank by interpolating the blog's own
    published rank-checkpoint guide (e.g. 30位10350/50位7200/...).

    The blog only discloses this rough guide for rank 30 and below, so
    ranks above the guide's lowest checkpoint have no estimate available.
    """

    def __init__(self, checkpoints: list[tuple[int, int]]):
        self.checkpoints = sorted(checkpoints)

    def estimate(self, rank: int) -> Optional[int]:
        if not self.checkpoints:
            return None
        if rank < self.checkpoints[0][0] or rank > self.checkpoints[-1][0]:
            return None
        for r, sales in self.checkpoints:
            if r == rank:
                return sales
        for (r_lo, s_lo), (r_hi, s_hi) in zip(self.checkpoints, self.checkpoints[1:]):
            if r_lo < rank < r_hi:
                ratio = (rank - r_lo) / (r_hi - r_lo)
                return round(s_lo + (s_hi - s_lo) * ratio)
        return None
