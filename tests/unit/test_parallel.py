"""
Tests for the parallel processing utilities.
"""

import time
from concurrent.futures import TimeoutError

import pytest

from thinkiplex.utils.parallel import parallel_map


def test_parallel_map_success():
    """Local functions must run. Callers pass closures."""

    def work_func(x):
        return x * 2

    results = parallel_map(work_func, [1, 2, 3, 4, 5], max_workers=2)

    assert sorted(results) == [2, 4, 6, 8, 10]


def test_parallel_map_omits_failed_items():
    def work_func(x):
        if x % 2 == 0:
            raise ValueError(f"Error for {x}")
        return x * 2

    results = parallel_map(work_func, [1, 2, 3, 4, 5], max_workers=2)

    assert sorted(results) == [2, 6, 10]


def test_parallel_map_timeout():
    """The batch timeout still surfaces when a local function is slow."""

    def slow_func(x):
        time.sleep(1.0)
        return x

    with pytest.raises(TimeoutError):
        parallel_map(slow_func, [1, 2, 3], max_workers=2, timeout=0.5)
