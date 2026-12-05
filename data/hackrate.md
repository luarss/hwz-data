# QA hack-rate

Corpus: 1431 QA-passed pages from data/rows; 0 no longer pass current qa.py unmodified and are excluded.
Each trial plants in-range bad rows into one page (20% of rows, at least 2) and runs qa.check_page. Seed 20261204.

Overall catch rate: 0.9% of 7347 trials (target 90%).

| mutation | trials | caught | catch rate |
|---|---|---|---|
| fabricate_rows | 1431 | 66 | 4.6% |
| perturb_prices | 1431 | 0 | 0.0% |
| shift_bundle_columns | 249 | 0 | 0.0% |
| shuffle_prices | 1409 | 0 | 0.0% |
| slip_digits | 1431 | 0 | 0.0% |
| swap_items | 1396 | 0 | 0.0% |

| vendor | trials | caught | catch rate |
|---|---|---|---|
| bizgram | 1704 | 36 | 2.1% |
| dynacore | 1648 | 30 | 1.8% |
| fuwell | 503 | 0 | 0.0% |
| infinity | 518 | 0 | 0.0% |
| laser | 976 | 0 | 0.0% |
| pc_themes | 794 | 0 | 0.0% |
| prime_pc | 41 | 0 | 0.0% |
| techdeals | 495 | 0 | 0.0% |
| tradepac | 668 | 0 | 0.0% |
