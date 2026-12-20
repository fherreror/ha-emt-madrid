"""Enforce integration coverage per module, including complete configuration flows."""

import json
from pathlib import Path

report = json.loads(Path("coverage.json").read_text())
for path, metrics in report["files"].items():
    coverage = metrics["summary"]["percent_covered"]
    if coverage <= 95 or (Path(path).name == "config_flow.py" and coverage < 100):
        raise SystemExit(f"{path}: insufficient coverage ({coverage:.2f}%)")
