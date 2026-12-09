| vendor | method | precision | recall | f1 | price_only_recall | latency | rows (pred/golden) | note |
|---|---|---|---|---|---|---|---|---|
| bizgram p1 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 0.4s | 0/194 | partial golden |
| bizgram p1 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 2521.5s | 0/194 | RuntimeError: fell back to provider openrouter |
| bizgram p1 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 1195.3s | 0/194 | RuntimeError: fell back to provider zai |
| bizgram p1 | nvidia | 1.00 | 1.00 | 1.00 | 1.00 | 1848.5s | 1516/194 | partial golden |
| bizgram p9 | baseline_text | 0.00 | 0.00 | 0.00 | 0.00 | 0.1s | 0/37 |  |
| bizgram p9 | gemini | 0.00 | 0.00 | 0.00 | 0.00 | 686.5s | 0/37 | RuntimeError: fell back to provider zai |
| bizgram p9 | groq | 0.00 | 0.00 | 0.00 | 0.00 | 1054.4s | 0/37 | RuntimeError: fell back to provider zai |
| bizgram p9 | nvidia | 0.00 | 0.00 | 0.00 | 0.00 | 2.0s | 0/37 | RuntimeError: quarantined: invalid_response: no rows returned for a page with numbers |

On 'partial golden' pages only part of the page is labelled, so precision and f1 are computed on predicted rows whose product matches a labelled product; rows column shows all predicted rows.
