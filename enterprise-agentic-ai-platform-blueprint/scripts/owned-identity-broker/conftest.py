"""Path bootstrap for the owned identity broker test module.

The broker's modules are packaged flat and import each other by module name
(``runtime`` imports ``protocol``), so they are not an installed package. The
blueprint's ``pytest.ini`` selects ``--import-mode=importlib``, which does not
put a test's own directory on ``sys.path``; this conftest does, the same way
the neighbouring script folders do. ``python3 -m unittest discover`` needs no
such help and does not read this file. It makes no AWS calls at import or
collection time.

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
"""
from __future__ import annotations

import sys
from pathlib import Path

_BROKER_DIR = Path(__file__).resolve().parent
if str(_BROKER_DIR) not in sys.path:
    sys.path.insert(0, str(_BROKER_DIR))
