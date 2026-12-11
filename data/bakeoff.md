| vendor | method | precision | recall | f1 | price_only_recall | latency | rows (pred/golden) | note |
|---|---|---|---|---|---|---|---|---|
| bizgram p1 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 0.8s | 0/194 | partial golden |
| bizgram p1 | gemini | 1.00 | 0.93 | 0.96 | 1.00 | 78.7s | 640/194 | partial golden |
| bizgram p1 | groq | 1.00 | 1.00 | 1.00 | 1.00 | 27.5s | 224/194 | partial golden |
| bizgram p1 | nvidia | 1.00 | 1.00 | 1.00 | 1.00 | 2263.9s | 1626/194 | partial golden |
| bizgram p3 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 1.1s | 0/757 |  |
| bizgram p3 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 4.5s | 0/757 | RuntimeError: quarantined: router_exhausted |
| bizgram p3 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 34.9s | 0/757 | RuntimeError: quarantined: router_exhausted |
| bizgram p3 | nvidia | 0.27 | 0.99 | 0.43 | 1.00 | 2947.4s | 2822/757 |  |
| bizgram p5 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 1.1s | 0/758 |  |
| bizgram p5 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 4.6s | 0/758 | RuntimeError: quarantined: router_exhausted |
| bizgram p5 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.2s | 0/758 | RuntimeError: quarantined: router_exhausted |
| bizgram p5 | nvidia | 0.99 | 0.93 | 0.96 | 0.95 | 652.2s | 717/758 |  |
| bizgram p9 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 0.2s | 0/37 |  |
| bizgram p9 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 4.5s | 0/37 | RuntimeError: quarantined: router_exhausted |
| bizgram p9 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 2.2s | 0/37 | RuntimeError: quarantined: invalid_response: no rows returned for a page with numbers |
| bizgram p9 | nvidia | 0.00 | 0.00 | 0.00 | 0.00 | 2.3s | 0/37 | RuntimeError: quarantined: invalid_response: no rows returned for a page with numbers |
| dynacore p1 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 0.5s | 0/134 |  |
| dynacore p1 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 4.4s | 0/134 | RuntimeError: quarantined: router_exhausted |
| dynacore p1 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.2s | 0/134 | RuntimeError: quarantined: router_exhausted |
| dynacore p1 | nvidia | 0.33 | 0.65 | 0.44 | 0.98 | 380.4s | 266/134 |  |
| dynacore p10 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 0.2s | 0/25 |  |
| dynacore p10 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 4.5s | 0/25 | RuntimeError: quarantined: router_exhausted |
| dynacore p10 | groq | 0.86 | 0.24 | 0.38 | 0.24 | 34.5s | 7/25 |  |
| dynacore p10 | nvidia | 0.86 | 1.00 | 0.93 | 1.00 | 61.5s | 29/25 |  |
| dynacore p2 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 0.9s | 0/176 | partial golden |
| dynacore p2 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 4.4s | 0/176 | RuntimeError: quarantined: router_exhausted |
| dynacore p2 | groq | 0.09 | 0.06 | 0.07 | 0.63 | 17.9s | 117/176 | partial golden |
| dynacore p2 | nvidia | 0.06 | 0.06 | 0.06 | 1.00 | 2545.6s | 2248/176 | partial golden |
| fuwell p2 | baseline_text | 1.00 | 0.40 | 0.57 | 0.40 | 0.4s | 135/340 |  |
| fuwell p2 | gemini | 1.00 | 1.00 | 1.00 | 1.00 | 51.9s | 340/340 |  |
| fuwell p2 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/340 | RuntimeError: quarantined: router_exhausted |
| fuwell p2 | nvidia | 0.96 | 0.96 | 0.96 | 1.00 | 339.5s | 340/340 |  |
| infinity p2 | baseline_text | 1.00 | 0.90 | 0.95 | 0.90 | 0.5s | 327/362 |  |
| infinity p2 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 4.6s | 0/362 | RuntimeError: quarantined: router_exhausted |
| infinity p2 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/362 | RuntimeError: quarantined: router_exhausted |
| infinity p2 | nvidia | 0.92 | 0.90 | 0.91 | 0.97 | 307.1s | 354/362 |  |
| laser p2 | baseline_text | 0.97 | 0.84 | 0.90 | 0.86 | 0.1s | 155/180 |  |
| laser p2 | gemini | 0.97 | 0.97 | 0.97 | 0.99 | 18.7s | 181/180 |  |
| laser p2 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/180 | RuntimeError: quarantined: router_exhausted |
| laser p2 | nvidia | 0.98 | 0.99 | 0.99 | 0.99 | 148.1s | 181/180 |  |
| pc_themes p2 | baseline_tesseract | 0.00 | 0.00 | 0.00 | 0.00 | 6.7s | 24/56 | partial golden |
| pc_themes p2 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 3.1s | 0/56 | RuntimeError: quarantined: router_exhausted |
| pc_themes p2 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/56 | RuntimeError: quarantined: router_exhausted |
| pc_themes p2 | nvidia | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/56 | RuntimeError: quarantined: router_exhausted |
| pc_themes p4 | baseline_tesseract | 0.67 | 0.14 | 0.23 | 0.16 | 2.5s | 27/133 |  |
| pc_themes p4 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 2.6s | 0/133 | RuntimeError: quarantined: router_exhausted |
| pc_themes p4 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/133 | RuntimeError: quarantined: router_exhausted |
| pc_themes p4 | nvidia | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/133 | RuntimeError: quarantined: router_exhausted |
| prime_pc p2 | baseline_tesseract | 0.00 | 0.00 | 0.00 | 0.00 | 5.1s | 1/11 | partial golden |
| prime_pc p2 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 2.7s | 0/11 | RuntimeError: quarantined: router_exhausted |
| prime_pc p2 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/11 | RuntimeError: quarantined: router_exhausted |
| prime_pc p2 | nvidia | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/11 | RuntimeError: quarantined: router_exhausted |
| prime_pc p8 | baseline_tesseract | 0.00 | 0.00 | 0.00 | 0.01 | 6.0s | 1/77 |  |
| prime_pc p8 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 2.7s | 0/77 | RuntimeError: quarantined: router_exhausted |
| prime_pc p8 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/77 | RuntimeError: quarantined: router_exhausted |
| prime_pc p8 | nvidia | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/77 | RuntimeError: quarantined: router_exhausted |
| techdeals p3 | baseline_text | 1.00 | 0.40 | 0.57 | 0.40 | 0.1s | 24/60 |  |
| techdeals p3 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 4.4s | 0/60 | RuntimeError: quarantined: router_exhausted |
| techdeals p3 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/60 | RuntimeError: quarantined: router_exhausted |
| techdeals p3 | nvidia | 0.90 | 0.92 | 0.91 | 1.00 | 39.3s | 61/60 |  |
| tradepac p2 | baseline_tesseract | 0.00 | 0.00 | 0.00 | 0.00 | 4.4s | 1/84 | partial golden |
| tradepac p2 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 302.9s | 0/84 | RuntimeError: quarantined: router_exhausted |
| tradepac p2 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/84 | RuntimeError: quarantined: router_exhausted |
| tradepac p2 | nvidia | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/84 | RuntimeError: quarantined: router_exhausted |
| tradepac p8 | baseline_tesseract | 0.00 | 0.00 | 0.00 | 0.00 | 2.1s | 5/35 |  |
| tradepac p8 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 2.8s | 0/35 | RuntimeError: quarantined: router_exhausted |
| tradepac p8 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/35 | RuntimeError: quarantined: router_exhausted |
| tradepac p8 | nvidia | 0.00 | 0.00 | 0.00 | 0.00 | 0.0s | 0/35 | RuntimeError: quarantined: router_exhausted |

On 'partial golden' pages only part of the page is labelled, so precision and f1 are computed on predicted rows whose product matches a labelled product; rows column shows all predicted rows.
