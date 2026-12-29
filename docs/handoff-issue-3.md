# Handoff: issue #3, quarantine below 20%

Written 2026-12-28 for the agent that continues this work in a cloud loop. Read all of it before you act. Everything you need is in this file, the repo, and PR branch `feat/deterministic-parsers`. The earlier session's local scratch files and local agent worktrees are not available to you.

## Goal

Issue #3 closes when quarantine is below 20% of pages: 546 or fewer of 2,734. Every other item in the issue is done, apart from the unticked hack-rate sub-item, which the 2026-12-13 comments record as met at 90.04%.

A page is quarantined when its extracted rows fail `hwz_ocr.qa.check_page`. The page status is in `data/page_state.jsonl`, joined to the vendor through `data/manifest.jsonl` on `sha256`.

## State on 2026-12-28

- `master`: 1,731 of 2,734 pages quarantined (63.3%).
- Branch `feat/deterministic-parsers` (this PR) adds deterministic, no-LLM parsers for six vendors in `hwz_ocr/parsers/`. It holds code and tests only, no `data/` changes.
- Tests on the branch: `452 passed, 8 skipped, 1 xfailed`. `uv run ruff check` passes.
- LLM re-extraction is blocked by free-tier quota. Do not plan on it.

Pages the parsers recover, out of the quarantined pages for each vendor:

| Vendor | Recovered | Quarantined | How it was measured |
|---|---|---|---|
| dynacore | 165 | 272 | offline replay only |
| bizgram | 152 | 852 | offline replay only |
| techdeals | 46 | 164 | offline replay only |
| fuwell | 27 | 94 | real `process` run, confirmed |
| laser | 13 | 214 | real `process` run, confirmed |
| infinity | 1 | 19 | real `process` run, confirmed |
| Total | 404 | | |

If all 404 hold, quarantine is about 1,327 pages (48.5%). The target needs about 780 more pages.

pc_themes, tradepac and prime_pc are scanned PDFs with no text layer (116 quarantined pages). About 45 more pages in the other vendors are image-only. Deterministic parsing cannot recover these. Leave them.

## Why the count is still high

All five parser authors found the same thing: on several hundred pages the parser extracts correct rows and the QA gates reject them. The gates treat numbers that are not prices as source prices, and grounding searches too narrow an area for a row's price. The owner approved fixing the gates on 2026-12-28, under the rules below.

## Measured after the gate fixes (2026-12-28, commit 51a16fc)

A real `process --no-llm --retry-quarantined` run for the six parser vendors gives 1,154 of 2,734 pages quarantined (42.2%), down from 1,731 (63.3%). The target is not met. The run was not committed.

| Vendor | Recovered | Still quarantined |
|---|---|---|
| dynacore | 165 | 107 |
| bizgram | 169 | 683 |
| techdeals | 105 | 59 |
| fuwell | 75 | 19 |
| laser | 62 | 152 |
| infinity | 1 | 18 |

- Offline hack rate: 58.30% to 61.82%. `bizgram_p3` is no longer skipped, and no other golden page changed its catch rate. The run with the vision verifier has not been repeated; `hackrate.yaml` checks out `master`, so run it after the merge.
- `requalify --dry-run` on the same data: `accepted_now_failing` is 173 before the fixes and 60 after. The 60 are all bizgram pages that passed before. They fail because prices after one or two leader dots are now counted, and spot checks show their stored rows lack some of those prices. Nothing demotes them.
- Tests: 469 passed, 8 skipped, 1 xfailed. `ruff check` passes.
- Sections 3 and 4 below are not started. Infinity's remaining pages need PDF word positions, because the layout text cannot tell its capacity columns apart.

## Rules. These do not change.

1. Correct rows come first, pass rate second. Never shape parser output to satisfy a gate. A row must match the PDF: product name, price, and bundle CPU for grid cells.
2. Do not change `PRICE_COVERAGE_THRESHOLD`, `UNGROUNDED_ROW_RATIO_LIMIT`, the 0.6 numeric-recall gate, or any gated-vendor set in `hwz_ocr/qa.py`. Do not add special cases for one page or one sha.
3. A gate fix must rest on a property of the source that separates a non-price from a price, or that locates a row's own price. It must not hide real prices from the gate, and it must not let a neighbour's price count as grounded.
4. Run the hack rate before and after every gate fix: `uv run python -m hwz_ocr hack-rate --min-rate 0`. The offline baseline on this branch is 58.30% (554 injections). No injection kind on any golden page may get a lower catch rate. If a golden page that was skipped now passes, report its new injections separately; do not let them move the average. Do not commit `data/hackrate.md` from an offline run, because the committed file holds the 90.04% run that used the vision verifier.
5. One fix per commit. Each gate fix needs two tests with small synthetic layouts: the real case now passes, and a wrong row (dropped price, or a neighbour's swapped price) is still caught.
6. Code style: readable code, no comments in code, meaningful names, small functions, no new dependencies. Use `uv run` for all Python. Use Conventional Commits.
7. `uv run ruff check` and `uv run pytest -q` (about 10 minutes) must pass before you call a step done.
8. Do not edit `data/` by hand. It changes only through `python -m hwz_ocr` commands.

## How to measure

The real measurement for one vendor is:

```bash
uv run python -m hwz_ocr process --no-llm --retry-quarantined --vendor fuwell
```

It retries only quarantined pages and never touches pages that are `done`. Then count statuses:

```bash
uv run python - <<'EOF'
import collections
import json

manifest = {}
for line in open("data/manifest.jsonl"):
    entry = json.loads(line)
    manifest[entry["sha256"]] = entry["vendor"]
counts = collections.Counter()
for line in open("data/page_state.jsonl"):
    record = json.loads(line)
    for status in record["pages"].values():
        counts[(manifest[record["sha256"]], status)] += 1
for key, count in sorted(counts.items()):
    print(*key, count)
quarantined = sum(count for (_, status), count in counts.items() if status == "quarantined")
total = sum(counts.values())
print(f"quarantined {quarantined} of {total} = {quarantined / total:.1%}")
EOF
```

To test a code change without keeping the data, run the command and then `git checkout -- data && git clean -fdq data`. Bizgram and dynacore take a long time, because they read every PDF page with pdfplumber.

`uv run python -m hwz_ocr requalify --dry-run` shows how stored results fare under the current gates. Its `accepted_now_failing` number must not rise because of a gate fix.

## Work to do, in this order

### 1. Gate fix: what counts as a source price

Files: `hwz_ocr/grounding.py` (`parse_layout`, `parse_line`, `add_cell`, `add_number`, `Block.owned_prices`) and `hwz_ocr/qa.py` (`price_candidates`, `candidate_is_price`, `recall_denominator`, `check_prices_covered`). Confirm each pattern on real pages before you fix it. Page ids are `{sha8}_p{N}`; the layout text is in `data/intermediate/{vendor}/{sha8}/p{N}.txt`.

- Barcodes: blocks that hold only a number above `MAX_PRICE_SGD` (20,000) count as prices, so `prices_covered` cannot reach 95%. About 232 old-layout bizgram pages. Examples: `043e21cc_p11`, `043e21cc_p12`, `043e21cc_p17`, `180fd5b9_p11`. This is the largest and safest fix. Do it first.
- CPU model numbers in bundle header or label lines ("Price 225 235", "14100 14400", "7600X 7700") count as prices. 53 fuwell page-1 pages (`12e19441_p1`, `805abb4a_p1`, `4dfb6339_p1`), laser page 1 (`66224b4b_p1`, `50657daa_p1`), techdeals 2025 page 1 (`1a6ab5c7_p1`, `71c92645_p1`, `d37536c0_p1`). Risk: a product can cost 225 or 7,600. The fix must use the header line, not the value.
- Spec numbers on card pages (6000 MHz, RTX 4080, "80M/144") count as prices or numeric tokens. Bizgram old page 8 (`043e21cc_p8`), laser (`ede65ebd_p8`, `db8c6aeb_p7`), techdeals (`09095bf1_p3`, `7d941539_p4`, `80eb645e_p4`). This is the hardest pattern to separate from prices. Skip it if you cannot do it safely.
- Dynacore cards print two prices for one item ("SRP S$x S$y"), about 28 page-1 pages (`0538bfb1_p1`, `074ddfa4_p1`). The dynacore parser gives no rows for these pages, so this needs parser work too.

### 2. Gate fix: grounding reach

File: `hwz_ocr/grounding.py` (`SourceLayout.is_grounded`, `wrapped_lines`, `prices_near`, `covered_numbers`, `candidates`, `best_matches`, `DOT_LEADER`). `swap_adjacent_prices` is the injection kind these changes put at risk. Watch it per golden page.

- Bizgram two-line items: `wrapped_lines` looks one line up and down, but a line from another column often sits between the name and the price. `DOT_LEADER` needs three dots, so "..20" is not read as a price. Example: `180fd5b9_p11`.
- Laser: a cell that starts with a number joins the name block ("Synology DS223J  2 Bay 285"): `4763931b_p3`, `cc0ce75b_p3`, `74b56a87_p3`. Spaced digits ("1 8 5") are not read as a price: `66224b4b_p1`. Nobody inspected 18 laser page-6 pages (`74b56a87`, `224017b7`, `5a78906e`).
- Techdeals: the layout text glues a price to the next panel on page 1 from 2025-12 on (`2c71cd4b_p1`, `80eb645e_p1`). Grounding looks three lines below a card title (`7d941539_p3`, `80eb645e_p4`).
- Dynacore: a `-` placeholder starts a new grounding block, so prices after a dash are not grounded (`08e041bc_p3`, `361ac005_p3`).

### 3. Parser gaps

Do these after the gate fixes, so you measure against the fixed gates.

- Bizgram: memory, HDD and CPU-by-board matrix tables on new-layout pages 1 and 2 (79 pages, `014e8391_p1`, `014e8391_p2`). Old pages 24 and 25, cards and upgrade tables (62 pages, `043e21cc_p24`).
- Laser: spec card pages give no rows (91 pages, `224017b7_p5`, `2761f814_p6`).
- Dynacore: promo "$" poster pages with no price column (about 55 pages, `07665bae_p6`, `6c15afc0_p6`).

### 4. Known defects in the merged parsers

Fix these before data is published. Each is a wrong or missing row on a page that passes QA.

- Dynacore `074ddfa4_p14`: row "Antenna: External x 4 = 59". The real product name is on another line.
- Laser: missing variants (Toshiba P300 142 is 3TB; Seagate Barracuda 778/739 is 16TB), wrong categories (Jabra rows under "MONITORS"), missed rows (Kioxia G4 Plus 319/635).
- Techdeals: clipped or wrong names with correct prices ("UPS" $108 is APC UPS 625VA; "512GB" $79), missing rows (APC 650VA $199, ADATA SC750 500G $85).
- Bizgram: some rows take a category from a nearby unpriced heading (`6ed27458_p4`). "8MP259.99" is split as "8MP2" and 59.99 on the page behind `tests/golden/bizgram_p5.json`.

### 5. Publish the data

After this PR is on `master`, run the OCR workflow (`.github/workflows/ocr.yaml`) once per vendor with `retry_quarantined`. Read the workflow file for the exact inputs: it takes `vendor`, `max_pages` (default 60) and `retry_quarantined`, and it re-dispatches itself with a resume cursor. Do not commit regenerated `data/` from a feature branch: the nightly download and OCR jobs commit to `master` every day and the files will conflict.

Then update `docs/verifier-audit.md` with the new quarantine table and comment on issue #3 with the measured numbers.

## One decision that belongs to the owner

The dynacore parser changes the layout text that QA reads for dynacore (`FLOW_LAYOUT_VENDORS` in `hwz_ocr/extract_text.py`). Under the new text, 49 dynacore pages that are `done` today fail `numeric_recall`: their stored LLM rows cover about half of the real price cells. Nothing demotes them automatically. `requalify --demote-failing` would move them to quarantine, which is the honest count and costs 49 pages. Do not run it. Report the number and let the owner decide.

## When to stop and ask

Stop and write a comment on issue #3 for the owner, then end the loop, when any of these is true:

- A gate fix lowers any hack-rate catch rate and you cannot narrow the fix to prevent that.
- You need to change a threshold or a gated-vendor set to make progress.
- Two measurements in a row show no drop in quarantine and no listed task is left.
- Quarantine is at or below 546 pages. Then the full hack rate with the vision verifier must run through `.github/workflows/hackrate.yaml` and stay at 90% or above before the issue closes.

Report honest numbers. If the target is not reachable, say so with the measured count and the reason for each remaining bucket. A true "48%, and here is why" is a better result than a 20% that rests on a loosened gate.

## Realistic outcome

These are estimates from agent reports, and some buckets were never fully audited. Gate fixes: 400 to 500 pages. Parser gaps: 250 to 300 pages. Together that lands near 570 to 650 quarantined (21% to 24%), close to the target but possibly short of it.
