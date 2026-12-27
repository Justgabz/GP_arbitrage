import importlib.util
import json
import re
from pathlib import Path

base = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("gp_filter_regen", base / "filter.py")
assert spec is not None and spec.loader is not None
filt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(filt)

records = json.loads((base / "annunci_valutati.json").read_text(encoding="utf-8"))

old_report = (base / "report_affidabilita.md").read_text(encoding="utf-8")
metrics = {}
for line in old_report.splitlines():
    if line.startswith("- **Metriche operative:**"):
        match = re.search(r"`([^`]*)`", line)
        if match and match.group(1) != "nessuno":
            for pair in match.group(1).split(", "):
                if "=" in pair:
                    key, value = pair.rsplit("=", 1)
                    try:
                        metrics[key] = int(value)
                    except ValueError:
                        pass
        break
if metrics:
    filt.fetch_metrics_snapshot = lambda: dict(metrics)  # noqa: E731

filt.genera_report(records)
text = (base / "report_affidabilita.md").read_text(encoding="utf-8")
momox_lines = [line for line in text.splitlines() if "**Momox:**" in line]
print({"records": len(records), "momox_lines": len(momox_lines), "metrics_preserved": len(metrics)})
for line in momox_lines[:3]:
    print(line)
