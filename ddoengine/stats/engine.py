"""The calculation engine ``_Engine``: one class composed of the mixins of the other submodules.

Each mixin holds one part of the calculation (see ``__init__`` for the map); the state they share (``self.build``, ``self.pool``,
``self.ctx``, ``self.values`` ...) is created by ``base.BaseMixin.__init__``. Depends on every mixin module.
"""
from __future__ import annotations

from .base import BaseMixin
from .defense import DefenseMixin
from .exports import ExportsMixin
from .sheet_values import SheetValuesMixin
from .sources import SourcesMixin
from .spellvalues import SpellValuesMixin
from .stances import StancesMixin
from .weapons import WeaponsMixin


class _Engine(BaseMixin, SourcesMixin, StancesMixin, SheetValuesMixin, DefenseMixin, SpellValuesMixin, WeaponsMixin, ExportsMixin):
    """État d'un calcul : sources, pool, contexte et résultats (usage interne de :func:`compute`)."""
