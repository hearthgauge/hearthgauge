"""``python -m ddoengine.legal``: the legality command line."""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
