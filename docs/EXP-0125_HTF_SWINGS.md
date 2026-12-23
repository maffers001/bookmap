# EXP-0125: breaks of higher-timeframe NQ swing highs

**Result: no pass.** Neither the 5-minute nor the 15-minute swing-high break beat
random long entries by a measurable amount. No order-flow study follows.

Rules frozen in `research/experiments/EXP-0125.yaml`. Long on the first trade one
tick above the level, 08:30 to 15:00 Chicago, stop 2 x 5-minute ATR, target twice
the stop, 60-minute time exit, one position per level type, 0.5 points cost.

Points are NQ index points for one contract. "Excess" is gross points per trade
minus random long entries from the same month, time of day and volatility with
the same exits. The interval is 97.5%, resampling whole days.

## Development: 20 April to 23 October 2026 (1-tick data, 135 sessions)

| Level | Trades | Gross | Net 0.5 | Net 1.0 | Drawdown 0.5 | Excess per trade (97.5%) |
|---|---|---|---|---|---|---|
| 5-minute (main) | 520 | +983.75 | +723.75 | +463.75 | 1564 | +0.91 (-6.55 to +9.16) |
| 15-minute (main) | 252 | -227.25 | -353.25 | -479.25 | 1728 | +0.73 (-9.39 to +10.30) |
| 40-point range (exploratory) | 469 | +172.00 | -62.50 | -297.00 | 1696 | -0.02 (-8.72 to +9.33) |
| Previous day's high | 10 | +308.25 | +303.25 | +298.25 | 103 | +31.17 (-8.76 to +73.68) |
| 25-minute break (earlier study) | 765 | -182.25 | -564.75 | -947.25 | 2110 | -1.40 (-7.48 to +5.12) |

## Held back: 29 December 2025 to 27 February 2026 (30-second bars, 44 sessions)

Opened once.

| Level | Trades | Gross | Net 0.5 | Net 1.0 | Drawdown 0.5 | Excess per trade (97.5%) |
|---|---|---|---|---|---|---|
| 5-minute (main) | 173 | +187.75 | +101.25 | +14.75 | 519 | +1.01 (-11.89 to +14.06) |
| 15-minute (main) | 99 | -73.25 | -122.75 | -172.25 | 817 | +0.33 (-13.09 to +14.51) |
| Previous day's high | 9 | -58.50 | -63.00 | -67.50 | 192 | -0.99 (-39.91 to +40.04) |
| 25-minute break (50 x 30s) | 254 | -715.75 | -842.75 | -969.75 | 1551 | -3.37 (-13.57 to +7.48) |

## Monthly net points (0.5 cost)

| Month | 5-minute | 15-minute | 40-point range | 25-minute |
|---|---|---|---|---|
| Dec 2025 (held back, few days) | -172.75 | -201.75 | | -114.50 |
| Jan 2026 (held back) | -37.75 | +360.25 | | -770.25 |
| Feb 2026 (held back) | +311.75 | -281.25 | | +42.00 |
| Apr 2026 (from 20th) | -228.00 | +139.00 | +352.50 | -237.50 |
| May | +1692.25 | +105.75 | +429.00 | +1102.75 |
| Jun | -17.00 | -83.50 | +416.75 | -796.50 |
| Jul | +223.50 | -405.00 | -157.50 | -570.50 |
| Aug | -215.25 | -498.25 | -357.50 | +255.75 |
| Sep | +208.25 | +429.00 | +479.00 | +658.25 |
| Oct (to 23rd) | -940.00 | -40.25 | -1224.75 | -977.00 |

Monthly trades, gross, drawdown and excess are in `results/EXP-0125/*.json`;
individual trades in `results/EXP-0125/trades_*.csv`.

## Reading

- The 5-minute break made money net in both periods, but May alone (+1692) is
  more than the whole development total (+724). Without May it lost about 970.
- Its margin over random entries is about 1 point per trade against a median
  stop of 60 to 70 points. That is indistinguishable from zero.
- 15-minute swings were not better than 5-minute swings.
- The previous day's high has only 19 trades across both periods and changed
  sign. It says nothing yet.

## What this cannot rule out

A small edge. With the trades actually taken and the spread of 60-minute
outcomes (standard deviation about 81 points), development could reliably detect
only about 11 points per trade for 5-minute levels and 16 for 15-minute levels.
The result also applies only to these exits and this definition of a swing.

## Data notes

- Both exports mixed clocks; they were corrected to UTC before the rules were
  frozen (`research/exp_0125_data.py`). 30-second and tick-built bars agree
  within 2 ticks on 99.7% of bars.
- The tick export is back-adjusted to the December contract. Levels still expire
  at rolls.
- `load_irt_csv` cannot parse these exports, so DuckDB reads them.
- 15-second bars cannot be made from 30-second bars, so the held-back 25-minute
  comparison uses 50 x 30-second bars.
- April 13 to 27 ticks have no prints from 15:15 to 17:00 Chicago.
- Found while checking: Bookmap folder `030426` holds 3 September 2026, not
  3 April. It is in the EXP-0119 sample, so that session had the wrong month and
  GEX label in work that used the sample. `070726` holds 2 July and `270326`
  starts 30 March. `200626` appears to copy `190526` (EXP-0119 excluded it).
  Not changed here.

## Run

```
python -m research.exp_0125_data
python -m research.exp_0125_audit
python -m research.exp_0125_htf_swing_breaks count
python -m research.exp_0125_htf_swing_breaks development
python -m research.exp_0125_htf_swing_breaks holdout   # refuses to run twice
python -m pytest -q research/test_htf_swings.py
```
