# Progress tracker

Status of the offline poker simulator work. Updated as each step finishes.

**Currently working on:** nothing. The repo is published (private) at
https://github.com/MatinEsmaeili00/poker-simulator. Next step is up to the team (see
"Future improvements" in README.md).

## To-do list

### Setup
- [x] Read the teammate's repo (`testing` branch, commit `75563b2`): `bot/`, `testing/strategies/`
- [x] Read the official server (`binaya07/ai-poker-server`, commit `23ebed7`): README, `engine.py`, `server.py`, tests
- [x] Read the course slides (`AI_Poker_Server_Overview_Transcript.pptx`): 6 players, 1000 chips, 10/20 blinds, 5 s timeout
- [x] Create this separate local git repo (no remote, so nothing can be pushed by accident)
- [x] Copy `bot/`, `testing/strategies/`, `run_bot.py`, `requirements.txt`, `LICENSE` unchanged from the teammate's repo
- [x] Copy `app/engine.py` unchanged from the official server
- [x] Create a `.venv` virtual environment and install `treys`

### Code
- [x] `testing/adapters.py`: run each bot the same way `bot/client.py` does, but without the network
- [x] `testing/simulator.py`: deal hands on the official engine, ask bots for actions, track stats
- [x] `testing/benchmark.py`: command-line tool, summary table, CSV export
- [x] `testing/test_simulator.py`: 36 automated tests, all passing

### Validation
- [x] Chip conservation (mixed table + "chaos" bot at 2/3/6/9 players)
- [x] No duplicate cards
- [x] Legal and illegal actions (10 illegal kinds, short all-in rule, only-all-in rule)
- [x] Folds, ties (with odd chip), all-ins (uncalled chips returned), side pots
- [x] Bots cannot see opponents' hidden cards
- [x] Same seed gives the same results; the cards don't depend on `--sims`
- [x] Treys (used by the bot) ranks hands the same way as the official engine (3000 random showdowns)
- [x] Mutation check: deliberately broke the simulator 5 different ways and confirmed the tests catch every one
- [x] Live check: played 4 hands on the REAL official server over WebSockets. 0 rejected actions, and the state messages have exactly the same fields as the simulator's
- [x] Benchmark 100 hands (seed 42)
- [x] Benchmark 1000 hands (seed 42)
- [x] Benchmark 10000 hands (seed 42)
- [x] Extra: hero vs each opponent type (1000 hands each)
- [x] Extra: 1000 hands with `--sims production` (to check the 200-sample default)

## Benchmark results

Command: `python -m testing.benchmark --hands N --seed 42` (6 players, 1000 chips, 10/20 blinds,
100-hand matches, 200 Monte Carlo samples). Table: montecarlo (hero) vs calling_station,
maniac, nit, random_bot, mirror.

### Hero (P1-montecarlo) at each size

| Hands | Hero hands played | Won | Win % | Net chips | Chips/hand | bb/100 | Illegal | Errors | Time | Hands/sec |
|---|---|---|---|---|---|---|---|---|---|---|
| 100 | 86 | 46 | 53.5% | -2,000 | -23.26 | -116.3 | 0 | 0 | 3.2 s | 30.8 |
| 1,000 | 552 | 256 | 46.4% | +6,611 | +11.98 | +59.9 | 1 | 0 | 27.8 s | 35.9 |
| 10,000 | 5,226 | 2,337 | 44.7% | +34,509 | +6.60 | +33.0 | 3 | 0 | 285.9 s | 35.0 |

### Whole table, 10,000 hands

| Player | Hands | Won | Win % | Net chips | bb/100 | Matches won | Busts | Illegal |
|---|---|---|---|---|---|---|---|---|
| P1-montecarlo (hero) | 5,226 | 2,337 | 44.7% | +34,509 | +33.0 | 37 | 145 | 3 |
| P2-calling_station | 2,033 | 947 | 46.6% | -185,144 | -455.3 | 0 | 186 | 0 |
| P3-maniac | 2,012 | 1,629 | 81.0% | -34,760 | -86.4 | 25 | 161 | 5 |
| P4-nit | 9,496 | 1,591 | 16.8% | +227,832 | +120.0 | 69 | 107 | 3 |
| P5-random_bot | 2,515 | 1,215 | 48.3% | -130,185 | -258.8 | 9 | 174 | 147 |
| P6-mirror | 5,532 | 2,542 | 46.0% | +87,748 | +79.3 | 46 | 136 | 2 |

186 matches finished; all profits add up to 0; no bot ever took more than 29 ms per decision.
Illegal-action reasons: random_bot 145 + maniac 5 "Raise target must exceed the current bet";
montecarlo 3, nit 3, random_bot 2, mirror 2 "A short all-in did not reopen raising".

### Hero vs each opponent type (1,000 hands per table, hero vs 5 copies)

`python -m testing.benchmark --hands 1000 --seed 42 --vs-each --opponents all`

| Opponents | Hero hands | Win % | Net chips | bb/100 | Illegal |
|---|---|---|---|---|---|
| calling_station | 1000 | 16.3% | +77,226 | +386.1 | 0 |
| fold_bot | 1000 | 34.7% | +4,310 | +21.6 | 0 |
| maniac | 897 | 23.5% | +113,940 | +635.1 | 0 |
| mirror | 680 | 30.4% | +7,000 | +51.5 | 1 |
| mirror_loose | 774 | 26.5% | +13,000 | +84.0 | 0 |
| **mirror_tight** | 505 | 25.5% | **-8,000** | **-79.2** | 0 |
| **nit** | 420 | 32.6% | **-10,000** | **-119.0** | 0 |
| random_bot | 742 | 28.6% | +55,996 | +377.3 | 1 |
| stab_bot | 1000 | 36.8% | +8,815 | +44.1 | 0 |

The bot beats loose, passive and random opponents but **loses to tight ones (nit, mirror_tight)**.
1,000 hands is still noisy, so confirm with more hands and other seeds before changing the bot.

### 200 samples vs production samples (1,000 hands, seed 42, default table)

| Setting | Hero net | Hero bb/100 | Best players | Hero avg / max decision | Hands/sec |
|---|---|---|---|---|---|
| `--sims 200` | +6,611 | +59.9 | nit, mirror, then hero | 6.4 / 19 ms | 35.9 |
| `--sims production` | +4,000 | +36.4 | mirror, nit, then hero | 86 / 207 ms | 2.5* |

Same overall picture, about 14x faster with 200 samples. *The production run shared the CPU with
the vs-each run, so its speed is a little pessimistic. Even at production counts the slowest decision
(207 ms) is far below the server's 5 s timeout.

### Documentation
- [x] `testing/README.md`: how to use it, how bankrupt players are handled, and a teaching section
- [x] `README.md` at the repo root: what this repo is and where each file came from
- [x] Ask for approval before the first git commit (approved 2026-11-30)

### Publishing to GitHub
- [x] Check permissions: team code is MIT (OK to include with its `LICENSE`); the official
      server has **no license file**, so its engine is not stored in the repo
- [x] `testing/get_engine.py`: download the official engine at the tested commit and check its fingerprint
- [x] `.gitignore`: virtual env, caches, `app/`, results, credentials, editor/OS files, slides
- [x] Professional root `README.md` (architecture, install, commands, results, known issues, future work)
- [x] Run all 36 tests again with a freshly downloaded engine: all pass (10.6 s); the
      100-hand seed-42 benchmark gives the same result as before (hero −2,000)
- [x] Fresh clone + new virtual env + `pip install -r requirements.txt` + `get_engine` + tests,
      exactly like a teammate would: all 36 pass, no stray files
- [x] First commit, create the private GitHub repo `poker-simulator`, push

## Findings about the existing code (nothing was changed)
1. **Our bot makes rare illegal actions** (3 in 10,000 hands): "A short all-in did not reopen raising".
   `bot/state.py`'s `can_raise` doesn't know this server rule, so nit and mirror (which use the same
   `ParsedState`) hit it too. On the real server this becomes a timeout **fold**, even with a strong hand.
   Possible fix (for the bot owner): remember the `current_bet` you last acted at, and treat
   `can_raise` as False if `current_bet - that < minimum_raise` (only call or fold then).
2. **random_bot and maniac** sometimes "raise" all-in to an amount that doesn't exceed the current
   bet (when their whole stack is smaller than the call). The engine rejects it; they should call instead.
3. `bot/client.py` says `TIME_BUDGET_S = 10.0` ("15 s window"), but the server's timeout is 5 s.
   Decisions take about 6 ms at 200 samples and 50-200 ms at production counts, so this is fine in practice.
4. `bot/cards.py` maps suits to the wrong treys letters (hearts->'s', ...). Every suit maps consistently,
   so equity is still correct (confirmed by the treys-vs-engine test). Only the comment is misleading.
5. `bot/init.py` should probably be `bot/__init__.py`. It works anyway (Python "namespace package").

## Log
- 2026-11-25: Analysis finished. Plan presented.
- 2026-11-26: Changed plan: use the official server's `PokerEngine` directly instead of writing a new engine (the class will test on that engine).
- 2026-11-26: Simulator, adapters, benchmark, 36 tests, and docs written. All tests pass.
- 2026-11-26: Benchmarks run (100 / 1,000 / 10,000 hands, vs-each, production samples). Results above.
- 2026-11-30: Approved to publish. The official engine is now downloaded at setup
  (`python -m testing.get_engine`) instead of stored in git, because its repo has no license.
- 2026-11-30: Tests rerun (36/36), fresh-clone install checked, first commit pushed to the
  private GitHub repo `MatinEsmaeili00/poker-simulator`.
