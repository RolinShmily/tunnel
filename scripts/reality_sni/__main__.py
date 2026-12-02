#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from reality_sni.cli import main
else:
    from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
