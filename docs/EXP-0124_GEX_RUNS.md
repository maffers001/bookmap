# EXP-0124 · Low GEX and five-minute breakout runs

**Verdict: wait for data.** The frozen test needs 231 usable days in each
prior-close GEX regime. Local parquet currently ends on 13 November 2026.
There are **0** sessions after that date, so breakout outcomes were not read.

The protocol is [EXP-0124](../research/experiments/EXP-0124.yaml). It uses
every eligible immediate rolling-high break, not the EXP-0123 Bookmap split.
Low GEX means the latest SqueezeMetrics SPX close strictly before the session
ranks in the bottom third of 252 closes. The cache hash matched
`db87f0c9…a441`. Sessions `200626`, `220626` and `300326` are not fresh.

Coverage is in `results/EXP-0124/coverage.json`. Do not reuse the EXP-0122
discovery gap as confirmation.
