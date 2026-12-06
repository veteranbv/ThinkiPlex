"""
Utilities for parallel processing.

This module provides functions for running tasks in parallel.
"""

import concurrent.futures
from typing import Callable, Iterable, List, Optional, TypeVar

from .logging import get_logger

logger = get_logger()

T = TypeVar("T")
R = TypeVar("R")


def parallel_map(
    func: Callable[[T], R],
    items: Iterable[T],
    max_workers: int = 4,
    timeout: Optional[int] = None,
) -> List[R]:
    """func may be a closure.

    timeout is the budget in seconds for the whole batch.
    """
    results = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_item = {executor.submit(func, item): item for item in items}

        for future in concurrent.futures.as_completed(future_to_item, timeout=timeout):
            item = future_to_item[future]
            try:
                results.append(future.result())
                logger.debug(f"Successfully processed {item}")
            except Exception as e:
                logger.error(f"Error processing {item}: {e}")

    return results
