"""``python -m ddoagent.gate``: the command line of the delivery gate (see ``cli.main``)."""
from __future__ import annotations

import sys

from .cli import main

sys.exit(main())
