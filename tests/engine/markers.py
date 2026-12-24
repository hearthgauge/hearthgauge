"""Skip markers for tests that need material the public repository does not have.

Set ``DDO_PUBLIC=1`` (``python tools/run_tests.py --public`` does it) to skip them; without it they run as before.

    from tests.engine.markers import requires_kb

    @requires_kb
    class ReportOnPrivateBuilds(unittest.TestCase): ...

* ``requires_kb``       needs the private knowledge base or the private build files (``data/builds``, ``data/forum``, ...).
* ``requires_research`` needs the private research notes or measurement files.
* ``requires_agent``    needs the withheld agent or generator modules (questionnaire, Top Gear, gear sets).
"""
from __future__ import annotations

import os
import unittest

PUBLIC = os.environ.get("DDO_PUBLIC") == "1"


def _marker(what: str):
    return unittest.skipIf(PUBLIC, f"needs {what}, which the public repository does not have")


requires_kb = _marker("the private knowledge base and build files")
requires_research = _marker("the private research notes")
requires_agent = _marker("the withheld agent and generator modules")
