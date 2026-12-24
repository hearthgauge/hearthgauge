"""Relaxed cyclic-GC thresholds for the long engine runs (leaf module, standard library only).

``relaxed_gc`` raises the generation thresholds of the cyclic collector for the duration of a ``with`` block and restores the previous ones in a
``finally``. It never lowers a threshold a caller already raised. Only the timing of the collection of cyclic garbage moves: no output changes.
"""
from __future__ import annotations

import contextlib
import gc

#: [M] engine loops 21 and 46, 2026-12-08: the default (700, 10, 10) spends 10-25 % of a long run in collections (a sheet computation allocates a few
#: hundred thousand containers while the cache holds millions); (50000, 20, 100) is the loop 21 value of the gear-set proposer. Measured in loop 46.
GC_THRESHOLD = (50000, 20, 100)


@contextlib.contextmanager
def relaxed_gc(threshold=GC_THRESHOLD):
    """Raise the GC thresholds to at least ``threshold`` inside the block, restore the old ones after (also on an exception)."""
    old = gc.get_threshold()
    gc.set_threshold(*(max(a, b) for a, b in zip(old, threshold)))
    try:
        yield
    finally:
        gc.set_threshold(*old)
