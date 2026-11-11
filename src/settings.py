from __future__ import annotations

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def data_directory() -> Path:
    return Path(os.environ.get("PAS_DATA_DIR") or PROJECT_ROOT / "data").expanduser().resolve()
