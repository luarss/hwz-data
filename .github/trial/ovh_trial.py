import json
import random
from pathlib import Path

import requests

from hwz_ocr import cli
from hwz_ocr.llm.providers import PROVIDER_SPECS
from hwz_ocr.manifest import load_manifest

SAMPLE = {"bizgram": 9, "laser": 4, "dynacore": 3, "tradepac": 2, "techdeals": 1, "pc_themes": 1}
DATA = Path("data")

spec = next(s for s in PROVIDER_SPECS if s.name == "ovh")
models = requests.get(f"{spec.base_url}/models", timeout=30)
print("models", models.status_code, [m["id"] for m in models.json().get("data", [])], flush=True)

manifest = load_manifest(cli.manifest_path_for(DATA))
state = [json.loads(line) for line in (DATA / "page_state.jsonl").read_text().splitlines()]
pages = {vendor: [] for vendor in SAMPLE}
for record in state:
    entry = manifest.get(record["sha256"])
    for number, status in record["pages"].items():
        if entry and entry.vendor in pages and status == "quarantined":
            pages[entry.vendor].append((entry.sha256, int(number)))
chosen = []
for vendor, count in SAMPLE.items():
    chosen += random.Random(3).sample(sorted(pages[vendor]), min(count, len(pages[vendor])))
random.Random(7).shuffle(chosen)

for sha, number in chosen:
    entry = manifest[sha]
    report = {"vendor": entry.vendor, "sha": sha[:8], "page": number, "pdf": entry.paths[0]}
    try:
        source = cli.load_page_source(entry, number, DATA, True)
        result = cli.llm_result(entry, number, source, True)
        report |= {
            "status": str(result.status) if result else "pending",
            "reason": result.quarantine_reason if result else None,
            "method": str(result.method) if result else None,
            "model": result.model if result else None,
            "rows": [r.model_dump(exclude_none=True) for r in result.rows] if result else [],
        }
    except Exception as error:
        report |= {"status": "error", "reason": repr(error)[:300], "rows": []}
    print("PAGE " + json.dumps(report), flush=True)
