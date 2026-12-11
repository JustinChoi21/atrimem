"""`python -m atrium.cli <command> [--data DIR]` — the operations CLI entry point."""

import sys

from atrium.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
