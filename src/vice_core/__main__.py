"""Module entry point for zero-install execution via ``python -m vice_core``."""

from __future__ import annotations

import sys

from vice_core.cli import main

if __name__ == "__main__":
    sys.exit(main())
