"""Pytest configuration ensuring phase1-foundations/python is importable."""

import sys
from pathlib import Path

_PYTHON_ROOT = str(Path(__file__).resolve().parent.parent)
if _PYTHON_ROOT not in sys.path:
    sys.path.insert(0, _PYTHON_ROOT)
