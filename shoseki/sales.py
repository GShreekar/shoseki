import math

from .models import RankedBook


class SalesEstimator:
    """Estimates sales for a given rank by interpolating the blog's own
    published rank-checkpoint guide (e.g. 30位10350/50位7200/...).

    For ranks between published checkpoints, piecewise linear interpolation is used.
    For ranks above the first checkpoint (e.g. ranks 1–29), a power-law regression
    (Zipf's law) fitted to the checkpoints is anchored to the top checkpoint to provide
    smooth, realistic extrapolated sales estimates.
    """

    def __init__(self, checkpoints: list[tuple[int, int]]):
        self.checkpoints = sorted(checkpoints)
        self._slope: float | None = None
        if len(self.checkpoints) >= 2:
            xs = [math.log(r) for r, s in self.checkpoints if r > 0 and s > 0]
            ys = [math.log(s) for r, s in self.checkpoints if r > 0 and s > 0]
            if len(xs) >= 2:
                x_mean = sum(xs) / len(xs)
                y_mean = sum(ys) / len(ys)
                denom = sum((x - x_mean) ** 2 for x in xs)
                if denom > 0:
                    slope = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys)) / denom
                    if slope < 0:
                        self._slope = slope

    def estimate(self, rank: int, extrapolate: bool = True) -> int | None:
        val, _ = self.estimate_with_meta(rank, extrapolate=extrapolate)
        return val

    def estimate_with_meta(self, rank: int, extrapolate: bool = True) -> tuple[int | None, bool]:
        """Returns (estimated_sales, is_extrapolated)."""
        if not self.checkpoints or rank <= 0:
            return None, False

        r_first, s_first = self.checkpoints[0]
        r_last, _ = self.checkpoints[-1]

        # Exact match on a published checkpoint
        for r, sales in self.checkpoints:
            if r == rank:
                return sales, False

        # Within checkpoints: piecewise linear interpolation
        if r_first < rank <= r_last:
            for (r_lo, s_lo), (r_hi, s_hi) in zip(self.checkpoints, self.checkpoints[1:]):
                if r_lo < rank < r_hi:
                    ratio = (rank - r_lo) / (r_hi - r_lo)
                    return round(s_lo + (s_hi - s_lo) * ratio), False

        # Above first checkpoint (e.g. ranks 1 to 29)
        if rank < r_first:
            if not extrapolate or self._slope is None:
                return None, False
            # Anchored power law: s = s_first * (rank / r_first) ^ slope
            est = s_first * math.pow(rank / r_first, self._slope)
            return round(est), True

        return None, False


def add_sales_estimates(books: list[RankedBook], checkpoints: list[tuple[int, int]], extrapolate: bool) -> None:
    """Fill in each book's estimated sales."""
    estimator = SalesEstimator(checkpoints)
    for book in books:
        book.estimated_sales, book.is_extrapolated = estimator.estimate_with_meta(book.rank, extrapolate)
