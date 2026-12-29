# Verifier audit

Status: **updated 2026-12-29 (master c783443f); hack rate met, quarantine not met.** Quarantine and hack-rate targets in issue #3 are not yet met, so this records what is measured and what is not.

## What the verifier is

Every extracted page goes through `hwz_ocr.qa.check_page` (numeric recall, price range, duplicate rows, row-count plausibility, non-empty, product-name sanity, row grounding, price coverage). A page that fails is quarantined; its rows are not published. Scanned pages without a text layer can additionally be checked by a vision verifier (`hwz_ocr.verify`).

Because a page that passes QA is not proof its values are right, the verifier is measured separately: `python -m hwz_ocr hack-rate` plants plausible bad rows into the hand-labelled pages in `tests/golden` and counts how many QA catches. Results are written to `data/hackrate.md`.

## Quarantine before and after

| date | pages | quarantined | share |
|---|---|---|---|
| 2026-12-04 (handoff) | 2,659 | 1,228 | 46% |
| 2026-12-09 | 2,696 | 703 | 26.1% |
| 2026-12-10 (`data/page_state.jsonl`) | 2,696 | 690 | 25.6% (before requalify under the current gates) |
| 2026-12-11 (after requalify, #42) | 2,696 | 1,835 | 68.1% |
| 2026-12-13 (master f5e2e6c) | 2,696 | 1,706 | 63.3% |

Target: under 20%, which is 539 pages or fewer.

Per vendor on 2026-12-10:

| vendor | pages | quarantined | share |
|---|---|---|---|
| bizgram | 1069 | 173 | 16% |
| dynacore | 471 | 138 | 29% |
| fuwell | 158 | 62 | 39% |
| infinity | 108 | 12 | 11% |
| laser | 302 | 110 | 36% |
| pc_themes | 200 | 47 | 24% |
| prime_pc | 8 | 0 | 0% |
| techdeals | 180 | 79 | 44% |
| tradepac | 200 | 69 | 34% |

Most of the drop from 46% came from QA and extraction fixes, not from loosening checks. About 300 of the remaining quarantined pages are dense board by CPU matrices (dynacore, laser, techdeals) where the model's output was cut short. Chunked extraction (#23) recovered 2 of 4 test pages, but costs about 30 minutes per page on the free tier, so re-extracting all of them is a matter of days of quota, not a code change.

## Month coverage

`data/coverage_baseline.json` lists 23 covered months and `pages.yaml` refuses to deploy if that list shrinks. 2026-01 and 2026-07 have no `data/prices/` file because every PDF in those months is byte-identical to an earlier month's (#14). They are accounted for as carried-over months, not as missing data.

## Hack rate

| measurement | overall catch rate |
|---|---|
| first complete golden set (#13) | 21.8% |
| after grounding fixes | 23.2% |
| with the vision verifier (#24, #25) | 36.9% |
| `--verify-scanned` at 0b8310e, 2026-12-10 | 88.58% (359 injections) |
| `--verify-scanned` at 41c167a (after #42), 2026-12-10 | **90.73%** (356 injections; drop_rows 55.6%, swap_adjacent_prices 69.8%) |

Target: 90%. Per corruption type in the latest run: swap_adjacent_prices 63.6%, drop_rows 44.4%, every other type 100%.

Honest caveats on that number:

- Five scanned golden pages are skipped because the clean page already fails QA (pc_themes_p2, pc_themes_p4, prime_pc_p2, tradepac_p2, tradepac_p8). The 88.58% is measured on the pages that survive, not on all 14. Without the vision verifier the offline rate is 56.3%, and the scanned vendors are caught 0% of the time on every corruption type.
- The golden set has 14 pages, 10 injections per page and kind at most. The rate has wide error bars.
- Grounding is gated per vendor. Gating a vendor lifts its catch rate but also quarantines published pages that fail grounding even though its golden page passes (share of published pages that would fail: techdeals 88%, dynacore 95%, bizgram 79%, pc_themes 57%, tradepac 56%). Hack rate and quarantine pull in opposite directions until grounding improves on those layouts.
- The price-coverage check now also gates bizgram (it catches every planted drop on the complete bizgram_p9 golden page). The partially labelled golden pages (`complete: false`: bizgram_p1, dynacore_p2, pc_themes_p2, prime_pc_p2, tradepac_p2) cannot pass a coverage check, because their source has unlabelled prices, so bizgram_p1 now drops out of the measurement; dynacore stays ungated for drops (its complete page dynacore_p1 has too few detectable price cells). Offline audit: the coverage gate adds about 10% more would-quarantine bizgram published pages on top of the grounding gate (747 of 879 text pages fail at least one check; 653 already fail grounding), which is the quarantine cost accepted in favour of hack rate.

## Bakeoff

Rerun on the 17-page golden set (run 48783725068, committed c5d09d0, 2026-12-11). Most gemini, groq and scanned-page rows are still `router_exhausted` (free-tier quota), which says nothing about quality, so means are over scored pages only:

| provider | scored pages | mean F1 | note |
|---|---|---|---|
| gemini | 3 | 0.98 | bizgram_p1 0.96, fuwell_p2 1.00, laser_p2 0.97 |
| nvidia | 10 | 0.76 | 0.91 to 0.99 on clean text pages; 0.06 to 0.44 on dense matrices (dynacore_p1/p2, bizgram_p3) |
| groq | 3 | 0.48 | bizgram_p1 1.00, dynacore_p10 0.38, dynacore_p2 0.07 |

Decision: groq is under 0.5 F1 and is dropped from the bakeoff defaults and from the text extraction order (`TEXT_ORDER`). It stays in the vision order and verifier preference, because no scanned-page or verifier-role result exists for it. The evidence is thin (3 pages, 2 of them hard), and the change is reversible by re-adding it. No scanned (vision) page has a scored result from any provider.

## Honest nulls

- Hack rate is not yet 90% and quarantine is not yet under 20%.
- The scanned vendors' extraction quality is unmeasured: no provider produced a scored vision page.
- Hack rate is 90.73% (run on 41c167a, 356 injections) but the figure excludes five skipped golden pages (bizgram_p1, pc_themes_p2/p4, tradepac_p2/p8), which fail QA when clean.
- The dropped-rows gap on published pages is real, at least for bizgram. `requalify --dry-run` on 2026-12-10 (master a6058ad) found 1,264 accepted pages that fail the current gates (bizgram 749, dynacore 182, laser 154, techdeals 89, infinity 58, fuwell 32). Counting them as quarantined would put quarantine near 72% (about 1,954 of 2,696), not the 25.6% in `page_state`. Spot check: bizgram 014e8391 p4 has 679 source price cells but only 479 rows, and rows such as `Asus RT-BE88U` (625) are absent from the published CSV. The old extraction dropped them; the new gates are right to flag them. Getting below 20% needs re-extraction of these pages (chunked, per #16), not looser gates.
- Salvage dry run (2026-12-11, after #42): `requalify --dry-run` would release 52 dynacore pages (320 -> 268 of 471 quarantined), 8 techdeals pages (168 -> 160 of 180) and 60 bizgram pages (922 -> 862 of 1,069). Laser releases none. About 120 pages in total, which moves overall quarantine from 72.5% to roughly 68%. Zero accepted pages newly fail. Salvage alone does not reach 20%; the rest needs re-extraction, which is limited by provider quota.
- Measured result (OCR run 48731699062, commit 28c77c1, 2026-12-11): the in-job `requalify` step released 119 pages. Quarantine went from 1,954 to 1,835 of 2,696 (72.5% to 68.1%), as predicted. Still far above the 20% target.
- Failure-mode breakdown of the 1,072 requalify-quarantined pages (2026-12-11, offline, master 6f91279). Bizgram: 330 pages fail both gates badly (10% or more of rows ungrounded and under 90% of source prices covered), so the old extraction truncated them and only re-extraction fixes them; another 80 are near-misses on coverage with few ungrounded rows. Dynacore: 130 pages pass coverage but fail grounding because the text layer interleaves neighbouring columns (for example `Rout7er3` where the price `73` is spliced into the name), so grounding against the layout cannot work there. Laser has 74 pages that pass grounding but fail coverage (under 90%), and techdeals has 52 pages that pass both. Both look like partial extractions. No gate loosening is justified by this: each bucket is either real dropped rows or an unreliable source text.

## Final numbers (2026-12-13, master f5e2e6c)

- Hack rate: **90.04%** (502 injections, `hack-rate --verify-scanned`, run 48971376737; data/hackrate.md). Weak spots: drop_rows 46.15%, swap_adjacent_prices 75%. Four golden pages are skipped because the clean page fails QA (bizgram_p1, bizgram_p3, dynacore_p10, tradepac_p2).
- Bakeoff: rerun on the complete golden set (#49); providers under 0.5 F1 dropped.
- Quarantine: **1,706 of 2,696 pages (63.3%)**, target 539 or fewer. The earlier 25.6% was measured under looser gates: the current gates flag pages the old extraction truncated. This is an honest null on the quarantine target, not a regression.
- What moved it: requalify salvage (-119 pages), retries (0 to 12 pages per run). Offline `requalify --dry-run` now changes nothing, and the grid parser (#54) has a ceiling of about 79 bizgram pages. Remaining recovery needs chunked re-extraction of roughly 1,000 dense bizgram, dynacore and techdeals pages, which is limited by provider quota (days), or a decision to relax the target.

## Deterministic parsers (2026-12-29, master c783443f)

Per-vendor parsers with no LLM (#57, #59), QA gate fixes, and a `no_llm` publishing run for six vendors (#58).

| vendor | pages | quarantined | share |
|---|---|---|---|
| bizgram | 1,079 | 600 | 56% |
| laser | 312 | 152 | 49% |
| dynacore | 481 | 101 | 21% |
| tradepac | 200 | 69 | 34% |
| techdeals | 186 | 51 | 27% |
| pc_themes | 200 | 47 | 24% |
| fuwell | 160 | 19 | 12% |
| infinity | 108 | 18 | 17% |
| prime_pc | 8 | 0 | 0% |
| **total** | **2,734** | **1,057** | **38.7%** |

Down from 1,731 (63.3%) on 2026-12-28. The target of 546 is not met.

Hack rate with the vision verifier: **91.10%** (517 injections, data/hackrate.md). drop_rows 51.4%, swap_adjacent_prices 82.5%. Skipped golden pages: bizgram_p1, dynacore_p10, tradepac_p8.

What remains:

- 101 pages are scanned PDFs, which the parsers cannot read.
- Bizgram holds 600. In an offline replay, about 200 fail numeric recall (mostly dense matrix tables), about 50 get no parser rows, and only 37 fail price coverage alone at 90% or more.
- Laser spec-card pages and dynacore promo posters give no parser rows.

Reaching 546 needs LLM re-extraction with more quota, or new parsers for the matrix, card and poster layouts. No threshold or gated-vendor set was changed.

Open for the owner:

- 49 published dynacore pages fail numeric recall under the new layout text. Nothing demotes them. Demoting them would raise quarantine by 49.
- `requalify --dry-run` reports 60 accepted bizgram pages that now fail price coverage. Their stored rows lack some prices.

## Table readers (2026-12-29, after #61 and #62)

Bizgram grid and capacity tables (#61) and laser two-line pen-drive names (#62), published with no LLM.

Quarantine: **970 of 2,734 (35.5%)**: bizgram 531, laser 134, dynacore 101, tradepac 69, techdeals 51, pc_themes 47, fuwell 19, infinity 18. The target of 546 is not met.

Hack rate with the vision verifier: **93.01%** (386 injections, at eb9fd5a3, data/hackrate.md). Six golden pages were skipped, three because no verifier provider could answer.
