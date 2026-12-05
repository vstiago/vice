"""Sample Python math helpers for vice bytecode tests."""


def square(x: int) -> int:
    """Return x squared."""
    assert x >= 0
    return x * x


class Accumulator:
    def total(self, values: list[int]) -> int:
        return sum([v * 2 for v in values])
