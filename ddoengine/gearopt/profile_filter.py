"""Opt-in account profile for the optimiser: the three narrow hooks ``Problem`` calls when ``profile`` is not None.

``Problem`` stores the profile and calls, each time behind an ``if self.profile is not None`` guard:

* ``item_ok(P, name, it)``        from ``Problem.item_allowed`` (after every existing check),
* ``augment_ok(P, adef, kind)``   from ``Problem.augment_opt`` (``aug`` and ``inline`` options),
* ``filter_filigrees(P)``         from the end of ``Problem.build_candidates``.

With ``profile=None`` none of this module is imported, so the default output is byte-identical. ``Problem`` imports this module late (same package), so the default path never loads ``accountprofile``. Patch points for tests: ``profile_filter.item_ok`` / ``augment_ok`` / ``filter_filigrees``.
"""
from __future__ import annotations

from .. import accountprofile
from ..accountprofile import ProfileError  # noqa: F401  (the CLI catches it here)


def _flt(P):
    """The ``accountprofile.ProfileFilter`` of a problem, built once from its profile and data."""
    f = getattr(P, "_profile_filter", None)
    if f is None:
        f = P._profile_filter = P.profile.bind(P.D)
    return f


def item_ok(P, name: str, it: dict) -> bool:
    """Does the profile accept this item (source kinds, strict owned pack, rare chest, only_* lists)?"""
    return _flt(P).item_ok(name, it)


def augment_ok(P, adef: dict, kind: str) -> bool:
    """Does the profile accept this augment (``aug``: source rule and ban regex; ``inline``: ban regex only)?"""
    return _flt(P).augment_ok(adef, kind)


def filter_filigrees(P) -> None:
    """Drop the filigree options the profile refuses (menu -> pack, raid, event, ban regex) and note how many went."""
    f = _flt(P)
    before = len(P.fils)
    P.fils = [o for o in P.fils if f.filigree_ok(P.D.filigrees[o.name])]
    if before != len(P.fils):
        P.notes.append(f"profile {P.profile.name!r}: {before - len(P.fils)} of {before} filigrees refused")


def describe(P) -> list:
    """Notes lines stating what the profile filters (added to the result so a report says it)."""
    return ["account " + line for line in P.profile.summary()]


def load(profile):
    """``accountprofile.load`` for ``optimise`` (path, dict, ``Profile`` or None)."""
    return accountprofile.load(profile)


def from_options(base, **opts):
    """``accountprofile.from_options`` for the command line (shortcut flags layered on a loaded profile)."""
    return accountprofile.from_options(base, **opts)
