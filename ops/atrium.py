"""Deprecated shim: `python -m ops.atrium` runs `python -m atrium.cli` (issue #144).

Kept for one release so a launchd plist written before the move keeps starting the server until
`install.sh` regenerates it. New invocations use `python -m atrium.cli`.
"""

import sys

from atrium.cli.main import main as main

if __name__ == "__main__":
    sys.exit(main())
