#!/usr/bin/env python3
"""Run the research harness from a repo checkout: python3 run.py --preset <name>."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tea.research_harness import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
