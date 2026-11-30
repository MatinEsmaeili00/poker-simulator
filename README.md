# poker-simulator

Texas Hold'em AI simulation and benchmarking framework built on the official tournament
engine, featuring automated testing, opponent strategies, reproducible experiments, and AI
performance evaluation.

Built for **LSU CSC 4444 (Artificial Intelligence)**. Our group's poker bot estimates its
chance of winning with **Monte Carlo simulation** and decides with pot odds. This repo lets
us measure how well that bot plays: it runs thousands of hands against a set of opponent
strategies **on the class server's own rules engine**, with no networking, browser or
delays, then reports wins, profit, illegal actions and speed.

```powershell
python -m testing.benchmark --hands 10000 --seed 42
```

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Repository layout](#repository-layout)
- [Installation](#installation)
- [Running the simulator](#running-the-simulator)
- [Running the tests](#running-the-tests)
- [Benchmark results](#benchmark-results)
- [Known issues](#known-issues)
- [Future improvements](#future-improvements)
- [Learning guide](#learning-guide)
- [Credits and licenses](#credits-and-licenses)

## Features

- **Official rules, not a copy.** Every hand runs on `PokerEngine` from the class server
  ([binaya07/ai-poker-server](https://github.com/binaya07/ai-poker-server)). It handles
  blinds, betting, minimum raises, all-ins, side pots and showdown. The simulator
  re-implements no poker rules.
- **Real bot code.** Each bot runs through the same steps as `bot/client.py`
  (`parse_state` → `monte_carlo_equity` → `choose_action`), just without the WebSocket.
- **Bots can't see hidden cards.** Each bot gets the server's own per-player view
  (`engine.snapshot(player_id)`), as a private copy.
- **10 strategies:** our `montecarlo` bot plus 9 testing opponents (calling station, fold
  bot, maniac, nit, random, stab bot, and three "mirror" bots).
- **Reproducible.** The same `--seed` deals the same cards and gives the same results.
  The deck has its own random generator, so changing `--sims` doesn't change the cards.
- **Configurable:** number of players, stacks, blinds, hands, match length, opponents
  (one type or a mixed table), and Monte Carlo sample counts.
- **Reports and CSV export:** hands played, wins, win rate, net profit, profit per hand,
  bb/100, matches won, busts, illegal actions, errors, decision time and hands per second.
- **36 automated tests:** chip conservation, duplicate cards, legal and illegal actions,
  folds, ties, all-ins, side pots, hidden cards, bankruptcy, reproducibility and server
  compatibility.

## Architecture

```mermaid
flowchart LR
    CLI["testing/benchmark.py<br/>command line, tables, CSV"] --> SIM["testing/simulator.py<br/>Simulator: hand loop + stats"]
    SIM -- "start_hand / place_action /<br/>snapshot / finalize_showdown" --> ENG["app/engine.py<br/>OFFICIAL PokerEngine<br/>(downloaded, unchanged)"]
    SIM -- "this player's view only" --> ADP["testing/adapters.py<br/>BotPlayer"]
    ADP --> BOT["bot/<br/>parse_state, monte_carlo_equity,<br/>choose_action"]
    ADP --> STR["testing/strategies/<br/>opponent bots"]
```

On the live server, `server.py` sits between the engine and the bots and adds WebSockets
and timers. **`testing/simulator.py` takes the place of `server.py`.** Every turn:

1. Ask the engine whose turn it is (`engine.current_turn`).
2. Give that bot **only its own view** (`engine.snapshot(player_id)`, sent as a JSON copy).
3. The bot runs `parse_state` → Monte Carlo equity → `choose_action`.
4. Send the action to the engine (`engine.place_action`). If the engine rejects it, it's
   counted as illegal, and the player checks if allowed or else folds, like the server's
   timeout rule.
5. After each hand, record profits and check that no chips appeared or disappeared.

**Matches and bankrupt players** follow the server's match rules. A player with 0 chips
sits out. After `--match-length` hands (default 100, like the server's `max_hands`), or
when only one player has chips left, the match ends and everyone starts a new match with
fresh stacks. The first dealer seat moves each match, for fairness.

## Repository layout

```
poker-simulator/
├── README.md               this file
├── PROGRESS.md             to-do list, detailed benchmark results, work log
├── requirements.txt        Python packages (treys; websockets for the live client)
├── LICENSE                 MIT license of the team code (see Credits)
├── run_bot.py              team's launcher for the live server (unchanged)
├── app/                    official engine: NOT in git, created by testing/get_engine.py
├── bot/                    our Monte Carlo bot (team code, unchanged)
│   ├── client.py           WebSocket client for the live server
│   ├── decision.py         choose_action + Monte Carlo sample counts per street
│   ├── equity.py           monte_carlo_equity (uses treys)
│   └── state.py, cards.py, logger.py, init.py
└── testing/
    ├── README.md           full user guide + teaching section
    ├── get_engine.py       downloads the official engine (one-time setup)
    ├── simulator.py        Simulator, SeededEngine, PlayerStats
    ├── adapters.py         STRATEGIES list, BotPlayer, make_table
    ├── benchmark.py        command-line tool
    ├── test_simulator.py   36 tests
    └── strategies/         opponent bots (team code, unchanged)
```

## Installation

You need **Python 3.11 or newer** (same as the official server; tested on 3.14.3) and
`git`. Run these from the repo root.

**Windows (PowerShell)**

```powershell
git clone https://github.com/MatinEsmaeili00/poker-simulator.git
cd poker-simulator
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m testing.get_engine
```

**macOS / Linux**

```bash
git clone https://github.com/MatinEsmaeili00/poker-simulator.git
cd poker-simulator
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m testing.get_engine
```

The last command downloads `app/engine.py` from the official server repo, pinned to the
exact commit we tested (`23ebed7`), and checks its SHA-256 fingerprint. To test against
the newest server code before a tournament, run `python -m testing.get_engine --ref main`
and then rerun the tests.

> The commands below use plain `python`. Either activate the environment first
> (`.venv\Scripts\Activate.ps1` on Windows, `source .venv/bin/activate` on macOS/Linux),
> or write `.venv\Scripts\python.exe` / `.venv/bin/python` instead of `python`.

## Running the simulator

Always run from the repo root.

```powershell
# The standard benchmark: our bot + 5 mixed opponents, 6 players, 1000 chips, 10/20 blinds
python -m testing.benchmark --hands 10000 --seed 42

# A quick check (about 30 seconds)
python -m testing.benchmark --hands 1000 --seed 42

# Our bot against each opponent type separately (one table per type)
python -m testing.benchmark --hands 1000 --seed 42 --vs-each --opponents all

# A table of one opponent type
python -m testing.benchmark --hands 2000 --seed 7 --opponents nit

# The bot's real Monte Carlo sample counts (slower, more accurate)
python -m testing.benchmark --hands 1000 --seed 42 --sims production

# Save results to CSV (one row per player, and one row per player per hand)
python -m testing.benchmark --hands 1000 --seed 42 --csv results/summary.csv --hand-csv results/hands.csv

# List all strategy names / all options
python -m testing.benchmark --list
python -m testing.benchmark --help
```

| Option | Default | Meaning |
|---|---|---|
| `--hands` | 1000 | Hands per table |
| `--seed` | random (printed) | Same seed gives the same run |
| `--players` | 6 | Players at the table (2 to 20) |
| `--stack` | 1000 | Starting chips |
| `--small-blind` / `--big-blind` | 10 / 20 | Blinds |
| `--match-length` | 100 | Hands before stacks reset (1 = fresh stacks every hand) |
| `--hero` | `montecarlo` | The bot being tested (seat 1) |
| `--opponents` | `calling_station,maniac,nit,random_bot,mirror` | Comma-separated list, or `all` |
| `--vs-each` | off | One table per opponent type |
| `--sims` | 200 | Monte Carlo samples per decision, or `production` (3000/3000/2000/2000 per street) |
| `--csv`, `--hand-csv` | off | CSV output files |
| `--quiet` | off | Only print the final tables |

**bb/100** (big blinds won per 100 hands) is the main score. It is the standard poker win
rate and lets you compare runs with different blinds or lengths. Full explanations of every
column are in [`testing/README.md`](testing/README.md#4-reading-the-output).

## Running the tests

```powershell
python -m unittest testing.test_simulator -v
```

All 36 tests take about 10 seconds. They cover chip conservation (including a "chaos" bot
at 2, 3, 6 and 9 players), no duplicate cards, legal and illegal actions, the short all-in
rule, folds, ties with an odd chip, all-ins, side pots, hidden cards, bankruptcy and match
resets, reproducibility, every strategy running without errors, treys ranking hands the
same way as the engine, and the command-line tool.

The tests were also checked by deliberately breaking the simulator in 5 different ways;
a test failed every time. Separately, 4 hands were played on the **real official server
over WebSockets**: 0 actions were rejected, and its state messages had exactly the same
fields as the simulator's.

## Benchmark results

Seed 42, 6 players, 1000 chips, 10/20 blinds, 100-hand matches, 200 Monte Carlo samples.
Table: `montecarlo` (our bot) vs calling_station, maniac, nit, random_bot, mirror.

**Our bot at each run size**

| Hands | Net chips | bb/100 | Illegal actions | Time | Hands/sec |
|---|---|---|---|---|---|
| 100 | −2,000 | −116.3 | 0 | 3.2 s | 30.8 |
| 1,000 | +6,611 | +59.9 | 1 | 27.8 s | 35.9 |
| 10,000 | +34,509 | +33.0 | 3 | 285.9 s | 35.0 |

**Whole table, 10,000 hands** (all profits add up to 0; slowest decision 29 ms)

| Player | Net chips | bb/100 | Matches won |
|---|---|---|---|
| nit | +227,832 | +120.0 | 69 |
| mirror | +87,748 | +79.3 | 46 |
| **montecarlo (ours)** | **+34,509** | **+33.0** | 37 |
| maniac | −34,760 | −86.4 | 25 |
| random_bot | −130,185 | −258.8 | 9 |
| calling_station | −185,144 | −455.3 | 0 |

**Our bot against each opponent type** (1,000 hands per table, our bot vs 5 copies)

| Opponents | bb/100 | | Opponents | bb/100 |
|---|---|---|---|---|
| maniac | +635.1 | | mirror | +51.5 |
| calling_station | +386.1 | | stab_bot | +44.1 |
| random_bot | +377.3 | | fold_bot | +21.6 |
| mirror_loose | +84.0 | | **mirror_tight** | **−79.2** |
| | | | **nit** | **−119.0** |

**What this shows:** the bot is profitable overall and beats loose, passive and random
players, but **loses to tight opponents** (nit, mirror_tight). Using the bot's real sample
counts (`--sims production`) gave the same picture (+36.4 bb/100 over 1,000 hands) at about
1/14 of the speed, with the slowest decision at 207 ms, far under the server's 5 s limit.
Poker results are noisy: confirm with more hands and several seeds before changing the bot.
Details are in [`PROGRESS.md`](PROGRESS.md#benchmark-results).

## Known issues

Found by the simulator in the existing bot code. **None of it has been changed yet.**

1. **Our bot occasionally makes an illegal raise** (3 times in 10,000 hands). After a
   player goes all-in for less than a full raise, players who already acted may only call
   or fold. `can_raise` in `bot/state.py` doesn't know this rule. On the live server, the
   rejected raise turns into an automatic **fold**, even with a strong hand. `nit` and
   `mirror` share the same code and have the same issue.
   *Possible fix:* remember the `current_bet` you last acted at, and treat `can_raise` as
   false when `current_bet - that < minimum_raise`.
2. **random_bot and maniac** sometimes "raise" all-in to an amount that doesn't exceed the
   current bet. The engine rejects it; they should call instead. These are test opponents
   only.
3. `bot/client.py` sets `TIME_BUDGET_S = 10.0`, but the server's turn timeout is 5 s.
   Measured decisions take 6 to 200 ms, so this doesn't matter in practice.
4. `bot/cards.py` maps suits to different treys letters than its comment says. The mapping
   is consistent, so equity is still correct (a test confirms this); only the comment is
   misleading.
5. `bot/init.py` was probably meant to be `bot/__init__.py`. It works anyway because
   Python treats `bot/` as a "namespace package".

**Simulator limitations (on purpose):**

- There is no real 5 s timer. Slow decisions are counted ("Over 5 s" column) but not cut
  off, so runs stay reproducible.
- The default of 200 Monte Carlo samples is lower than the bot's production counts, for
  speed. Use `--sims production` for final numbers.
- The first dealer seat rotates each match (the live server always starts with the first
  player who joined).
- The first run needs internet access to download the engine.

## Future improvements

- **Fix the short all-in raise rule** in `bot/state.py` (issue 1) and add a regression test.
- **Plug the leak against tight players:** tighten preflop ranges by position, respect big
  bets from players who rarely bet, and track simple opponent statistics (how often each
  opponent plays a hand and raises).
- **Stronger experiments:** run many seeds and report confidence intervals, and
  "duplicate" matches where the same cards are dealt to different seats to cancel out luck.
- **Speed:** run several tables at once with `multiprocessing`.
- **Continuous integration:** run the tests automatically on every push with GitHub Actions.
- **Charts:** plot profit over time from the per-hand CSV.
- **Before the class tournament:** run `python -m testing.get_engine --ref main` and the
  tests, in case the official engine changed.

## Learning guide

[`testing/README.md`](testing/README.md) is the full user guide. Its
[teaching section](testing/README.md#teaching-section-how-everything-works) explains
everything used in this project, from the ground up:

- **A.** The big picture (diagram of how the files fit together)
- **B.** The life of one hand
- **C.** The life of one decision
- **D.** The poker rules you need, with a worked side-pot example
- **E.** Monte Carlo equity and pot odds
- **F.** Every Python idea used in the code
- **G.** Reading results like a scientist (luck, sample size, bb/100)
- **H.** Ideas to try next

[`PROGRESS.md`](PROGRESS.md) has the to-do list, all benchmark results and the work log.

## Credits and licenses

| Part | Source | License | How it's included |
|---|---|---|---|
| `bot/`, `testing/strategies/`, `run_bot.py`, `requirements.txt`, `LICENSE` | Team repo [MatinEsmaeili00/CSC4444GroupProject](https://github.com/MatinEsmaeili00/CSC4444GroupProject/tree/testing), branch `testing`, commit `75563b2` | MIT, © 2026 Matin Esmaeili | Copied **unchanged**. MIT allows copying and redistribution as long as the copyright and license notice are kept, so `LICENSE` is included as is. |
| `app/__init__.py`, `app/engine.py` | Official server [binaya07/ai-poker-server](https://github.com/binaya07/ai-poker-server), commit `23ebed7` | **No license file** (checked on GitHub) | **Not stored in this repo.** Without a license we have no permission to redistribute it, so `testing/get_engine.py` downloads it unchanged from the official repo on each computer. |
| [treys](https://pypi.org/project/treys/) | PyPI | MIT | Installed with pip, not included. |
| Everything else (`testing/simulator.py`, `adapters.py`, `benchmark.py`, `get_engine.py`, `test_simulator.py`, the READMEs, `PROGRESS.md`) | Written for this project | | New |

To move the simulator into the team repo later, copy the new `testing/*.py` files and
`testing/README.md`. Nothing in `bot/` or `testing/strategies/` needs to change.
