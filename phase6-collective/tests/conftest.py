"""Conftest para habilitar imports de phase1-foundations y phase6-collective en pytest."""

import os
import sys

_tests_dir = os.path.dirname(os.path.abspath(__file__))
_phase6_dir = os.path.dirname(_tests_dir)
_repo_root = os.path.dirname(_phase6_dir)
_phase1_py = os.path.join(_repo_root, "phase1-foundations", "python")

for _p in (_phase6_dir, _phase1_py):
    if _p not in sys.path:
        sys.path.insert(0, _p)
