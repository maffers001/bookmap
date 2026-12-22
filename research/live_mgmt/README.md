# Live PA-05 Dynamic Trade Management (EXP-0101 / H92)

Offline study of whether causal Bookmap orderflow can improve the live
discretionary PA-05 NQ bracket (**12.5pt TP / 30pt SL**).

## Quick start

```powershell
cd c:\Work\Mat\bookmap

# 1) Rebuild fills in trade-processor (November files, account filter)
#    python src/process_fill_history.py --fills "tradefiles/Fill HistoryNOV-1.csv" --account "PA-APEX-184786-05"

# 2) Import + lockbox
python -m research.live_mgmt.import_trades

# 3) Stage 0 alignment
python -m research.live_mgmt.audit_alignment

# 4) Features (windowed depth/MBO)
python -m research.live_mgmt.extract_features

# 5) Policy sims
python -m research.live_mgmt.run_policies

# 6) IS board; freeze + OOS only when ready
python -m research.live_mgmt.run_exp_0101 --stage 5
python -m research.live_mgmt.run_exp_0101 --stage 5 --freeze-policy P1 --run-oos
```

Or open `Live_Trade_Management.ipynb`.

## Split

| Split | Rule |
|-------|------|
| IS | entry_date ≤ 2026-10-13 |
| OOS | 2026-10-15 … 2026-10-30 |
| FORWARD | entry_date ≥ 2026-11-01 (lockbox; outcomes sealed until freeze passes OOS) |

## Park note

Stage 0 parks if &lt;80 of the Oct corpus align or OOS aligned &lt;30. Missing
parquet sessions (late Oct / Nov) are the usual cause — convert with
`python -m research.extract.to_parquet --session <DDMMYY>` then re-run Stage 0+.
