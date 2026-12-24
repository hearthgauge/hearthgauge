"""``python -m ddoengine.gearsets``: the command line of the gear set proposer (:func:`ddoengine.gearsets.cli.main`)."""
import sys

from .cli import main

sys.exit(main())
