from __future__ import annotations

import runpy
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_examples_run() -> None:
    for path in sorted(EXAMPLES.glob("*.py")):
        runpy.run_path(str(path), run_name="__main__")
