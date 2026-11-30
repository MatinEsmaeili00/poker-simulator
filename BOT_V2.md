# Bot v2: what was wrong and what changed

The server engine (`app/`), `testing/simulator.py` and `testing/benchmark.py` are **unchanged**.
The original bot is frozen as `testing/strategies/montecarlo_v1.py` so you can compare them.

## Problems in v1
1. **Equity vs random hands.** v1 assumed every opponent holds two random cards. A raise from a tight
   player (nit, mirror_tight) means a strong hand, so v1 paid them off and lost (-119 and -79 bb/100).
2. **Almost never raised preflop.** Its open threshold was equity > 0.70 vs *all* opponents. Even AA has
   only about 0.49 against 5 random hands, so it limped or folded and never stole blinds.
3. **No fold equity, no bluffs, no position, fixed bet sizes.** It ignored how often opponents fold.
4. **Illegal raises.** It broke the "short all-in doesn't reopen raising" rule. The server turns that into a fold.
5. **Client time budget was 10 s.** The server timeout is 5 s.

## What v2 does
- **Opponent model** (`bot/opponents.py`). For each opponent it learns VPIP, preflop raise %, re-raise %,
  continue-vs-raise %, postflop aggression % and fold-to-bet %. It reads only state messages and never
  uses player names. Priors are used until enough hands are seen.
- **Ranges** (`bot/ranges.py`, `bot/preflop.py`). Opponents get weighted hand ranges, for example a player
  who raises 6% holds the top ~6%. Ranges narrow on each street they bet or call. Flush and straight
  draws count as strong. 10% of weight stays spread over all hands as a hedge.
- **Range equity** (`bot/equity.py: range_equity`). Monte Carlo against those ranges.
- **EV decisions** (`bot/decision.py`). It compares fold, check, call and several raise sizes in chips.
  This one rule produces value bets, bluffs, steals and folds, and adapts to how often opponents fold.
- **Legal-action guard.** Tracks the short all-in rule and clamps every raise.
- **Client** feeds every broadcast to the model. Time budget is now 3 s. Decisions take about 20-100 ms.

## Results (bb/100 for our bot, same seeds for both versions, 500-hand runs)
| Opponents (6 players) | v1 | v2 |
|---|---|---|
| mixed default table | +112 | +185 |
| all opponent types | +15 | +220 |
| nit | -59 | +44 |
| mirror_tight | -12 | +258 |
| mirror | -94 | +351 |
| calling_station | +245 | +657 |
| maniac | +159 | +161 |
| random_bot | +574 | +336 |
| fold_bot / stab_bot | +19 / +21 | +120 / +120 |
| 5 copies of v1 | -63 | +339 |

v2 also wins heads-up, 3-handed, short-stacked (200 chips) and deep (5000 chips) against v1, nit and mirror_tight.
There are 0 illegal actions and 0 errors.

## Known weaknesses
- **Against random_bot v2 wins less than v1.** Its ranges assume opponents bet stronger hands more often.
- **Against maniac when heads-up or with short stacks** v2 is worse than v1. Calls against all-in shoves
  could be looser.
- Results are noisy. Confirm with more seeds before tuning further.
