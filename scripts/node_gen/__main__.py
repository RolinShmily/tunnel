#!/usr/bin/env python3
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from node_gen.cli import run
else:
    from .cli import run

if __name__ == "__main__":
    raise SystemExit(run())
