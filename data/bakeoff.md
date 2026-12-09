| vendor | method | precision | recall | f1 | price_only_recall | latency | rows (pred/golden) | note |
|---|---|---|---|---|---|---|---|---|
| bizgram p1 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 0.8s | 0/194 | partial golden |
| bizgram p1 | gemini | 1.00 | 0.93 | 0.96 | 1.00 | 191.4s | 1798/194 | partial golden |
| bizgram p9 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 0.2s | 0/37 |  |
| bizgram p9 | gemini | 0.34 | 0.27 | 0.30 | 0.46 | 7.2s | 29/37 |  |

On 'partial golden' pages only part of the page is labelled, so precision and f1 are computed on predicted rows whose product matches a labelled product; rows column shows all predicted rows.
