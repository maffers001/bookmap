# EXP-0123 · Confirmed highs and +2s bid support

**Verdict: no nomination.** Confirmed swing highs ran a little more often than
other rolling highs, but the matched lift is under five points and the interval
includes zero. Bid support two seconds after the break is almost always present,
so the frozen matched comparison has too few control days to interpret. The
sample is also far below the 314 paired days required for 80% power. No fills,
costs or live changes.

## Baseline

[EXP-0123](../research/experiments/EXP-0123.yaml) was frozen before these
outcomes. Discovery is the same 148 sessions through 13 November 2026.
March–July is development; August–13 November is a stability check, not a
fresh sample.

The corrected swing rule requires two real lower highs on each side. On this
sample it changed **0** of the EXP-0122 labels: no retained break had its high
in the first two session bars. The old rule can still mark that case as a
swing, which the unit test covers. Raw breaks: 1,606. After the two-second
reference gap and incomplete five-minute paths: **1,563** events on 141 days.
EXP-0122 kept one 3 March break whose reference print arrived 26 seconds later.

Later unmatched day-mean run rates, +20 before −10: all breaks 31.2%, confirmed
swings 33.6%, other highs 27.7%. Those later unmatched rates match EXP-0122.

## Price comparison

Matched on 30-minute bins and March–July terciles of the 60-second approach
and the prior five-minute range.

| Period | Paired days | Swing run | Other run | Lift | 95% interval |
|---|---:|---:|---:|---:|---|
| March–July | 70 | 30.3% | 24.9% | +5.4 pp | −1.7 to +12.1 |
| August–13 November | 54 | 33.0% | 28.8% | +4.3 pp | −5.1 to +13.9 |

Later resolved races, target first among breaks that hit either barrier:
+3.3 pp (−6.5 to +13.5) on 51 days. Same direction, not a pass.

## Bookmap comparison

At +2 seconds, 583 confirmed breaks were still above the high and had a fresh
best bid. **542** already had the bid at or above the old high. Only **41**
did not. In the later period that control group is 16 events on 12 days.

The frozen match also uses progress through +2 seconds. That left **2** later
paired days. The −50 point print on those two days is not a result.

Unmatched later day means, delayed path: supported 34.4%, unsupported 27.8%.
The same events on the immediate path ran 42.7%. Waiting two seconds gives up
part of the move and does not create a usable support split. A March–July
median split on buyer volume at the high had a later matched lift of +1.0 pp
(−8.6 to +11.3). Ask-reload strata did not overlap, so that secondary split
has no paired days. Missing MBO on 2–5 March is stored as unknown.

## What this does not decide

Do not add a bid-support filter or a swing-only rule from this sample.
EXP-0124 keeps the low-GEX run test separate and sealed until fresh sessions
exist.
