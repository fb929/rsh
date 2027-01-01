#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rshInventory - thin wrapper for running from a checkout; the code lives in rsh/build_inventory.py."""

import os
import sys
# make the package next to this script win over any stale install (e.g. /opt/rsh),
# resolving symlinks so launching via a symlink in PATH still finds it
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from rsh.build_inventory import main

if __name__ == "__main__":
    main()
