# Offline poker simulator and benchmark

Plays thousands of hands between our Monte Carlo bot and the testing opponents,
**on the official class server's own rules engine** (`app/engine.py`), with no
WebSockets, no browser, and no waiting. Then it prints a results table and can
save CSV files.

```
python -m testing.benchmark --hands 10000 --seed 42
```

---

## 1. Setup (one time)

You need Python 3.11 or newer (same as the official server). From the repo root (the folder with `bot/` and `testing/`):

```powershell
python -m venv .venv                                     # make a private Python environment for this project
.venv\Scripts\python.exe -m pip install -r requirements.txt   # treys (+ websockets for the live client)
.venv\Scripts\python.exe -m testing.get_engine           # download the official engine into app/
```

Why the last step? The official server repo has no license file, so we don't store its
code in our repo. `testing/get_engine.py` downloads `app/engine.py` straight from the
official repo, at the exact version we tested, and checks its fingerprint (SHA-256).
`python -m testing.get_engine --ref main` gets the newest version instead (then rerun the tests).

Then run everything with `.venv\Scripts\python.exe` (Windows) or `.venv/bin/python` (Mac/Linux).
If you "activate" the environment first (`.venv\Scripts\Activate.ps1` on PowerShell,
`source .venv/bin/activate` on Mac/Linux), plain `python` works too.

> Always run from the **repo root**. The `-m` in `python -m testing.benchmark` means
> "run the module `testing/benchmark.py` as part of this project", so imports like
> `from bot.decision import ...` work.

## 2. Quick start

| What you want | Command |
|---|---|
| The standard benchmark | `python -m testing.benchmark --hands 10000 --seed 42` |
| A quick check | `python -m testing.benchmark --hands 100 --seed 42` |
| Our bot vs 5 copies of one opponent | `python -m testing.benchmark --hands 1000 --opponents maniac` |
| A custom mixed table | `python -m testing.benchmark --hands 1000 --opponents nit,maniac,random_bot` |
| One table per opponent type, then a comparison | `python -m testing.benchmark --hands 1000 --vs-each --opponents all` |
| Use the bot's real Monte Carlo sample counts | `python -m testing.benchmark --hands 1000 --sims production` |
| Heads-up (2 players) | `python -m testing.benchmark --hands 1000 --players 2 --opponents mirror` |
| Save results to CSV | `python -m testing.benchmark --hands 1000 --csv results/summary.csv --hand-csv results/hands.csv` |
| See every strategy name | `python -m testing.benchmark --list` |
| See every option | `python -m testing.benchmark --help` |

## 3. All options

| Option | Default | Meaning |
|---|---|---|
| `--hands N` | 1000 | Hands to play (per table). |
| `--seed N` | random (printed) | Same seed gives exactly the same run. |
| `--players N` | 6 | Seats at the table (2 to 20). |
| `--stack N` | 1000 | Starting chips per player. |
| `--small-blind N` / `--big-blind N` | 10 / 20 | Blinds. |
| `--match-length N` | 100 | Hands per match before everyone's chips reset (section 6). `1` = fresh stacks every hand. |
| `--hero NAME` | montecarlo | The bot being tested. It always sits in seat 1. |
| `--opponents A,B,C` | calling_station,maniac,nit,random_bot,mirror | Fill seats 2, 3, ... in this order, starting over if the list is shorter than the table. One name means every opponent is that bot. `all` means every strategy except the hero. |
| `--vs-each` | off | Play a separate table for each name in `--opponents` (hero vs N-1 copies of it), then print a comparison. |
| `--sims N` or `production` | 200 | Monte Carlo samples per decision for bots that use equity (section 9). |
| `--csv PATH` | none | One summary row per player. |
| `--hand-csv PATH` | none | One row per player per hand (good for graphs). |
| `--quiet` | off | Skip the progress lines. |

Strategies: `montecarlo` (our bot, `bot/decision.py`), plus the testing opponents in
`testing/strategies/`: `calling_station`, `fold_bot`, `maniac`, `mirror`, `mirror_loose`,
`mirror_tight`, `nit`, `random_bot`, `stab_bot`.

## 4. Reading the output

Example (`--hands 100 --seed 42`):

```
Player                  Hands    Won   Win %  Net chips  Chips/hand   bb/100  Matches won  Busts
P1-montecarlo *            86     46   53.5%      -2000      -23.26   -116.3            0      2
P4-nit                    100     12   12.0%      +4740      +47.40   +237.0            1      0
...
Player                 Decisions  Illegal  Errors   Avg ms   Max ms Over 5 s
P1-montecarlo                186        0       0      6.6     10.6        0
...
Hands: 100   Matches finished: 1   Time: 3.2 s   Hands/sec: 30.8
Chip check: all profits add up to 0 (must be 0)
```

| Column | Meaning |
|---|---|
| **Hands** | Hands this player was dealt into. Busted players sit out, so this can be less than `--hands`. |
| **Won** | Hands where the player won all or part of a pot (including when everyone else folded). |
| **Win %** | Won / Hands. On its own it can mislead: the maniac wins lots of tiny pots and loses huge ones. |
| **Net chips** | Total chips won minus chips lost, over all matches. **This is the number that matters.** |
| **Chips/hand** | Net chips / Hands. |
| **bb/100** | Big blinds won per 100 hands = Net / big blind / Hands x 100. This is the standard poker win rate, and it lets you compare runs with different blinds. |
| **Matches won** | Finished matches where this player ended with the most chips. |
| **Busts** | Times this player lost every chip. |
| **Decisions** | Times the bot was asked to act. |
| **Illegal** | Actions the official engine rejected (section 7). |
| **Errors** | Times the bot's code crashed (section 7). |
| **Avg ms / Max ms** | How long the bot took to decide, in milliseconds. |
| **Over 5 s** | Decisions slower than the server's 5-second turn timer. On the real server those would be auto-checked/folded. |
| **Hands/sec, Time** | Speed of the whole simulation. |
| **Chip check** | Sum of everyone's profit. It must always be 0, because chips only move between players. |

Under the tables there is a list of every illegal-action reason, with counts.

## 5. How it works: the official engine does the rules

`app/engine.py` is downloaded **unchanged** from the official server
(github.com/binaya07/ai-poker-server, commit `23ebed7`) by `python -m testing.get_engine`. It handles dealing, blinds,
turn order, checking, calling, raising, folding, all-ins, side pots and showdown.
We never re-implement any poker rule, so results match what the class will use.

`testing/simulator.py` does the job of the server's `server.py`, minus the networking:

1. `engine.start_hand()` shuffles, deals, and posts blinds.
2. While the hand is running: `player = engine.current_turn`.
3. Give that player **its own** view: `engine.snapshot(player)` (others' cards hidden).
4. Ask the bot (`testing/adapters.py`), then `engine.place_action(player, action, amount)`.
5. At a contested showdown, `engine.finalize_showdown()` pays out right away.
6. Record each player's profit, and check that no chips appeared or vanished.

## 6. Bankrupt players and stack resets

This works exactly like the official server's match rules:

- Every player starts a **match** with `--stack` chips (default 1000).
- Chips carry over from hand to hand inside a match. Nobody gets refilled.
- A player with **0 chips is not dealt in** and sits out the rest of that match. They
  are not asked to act, and those hands don't count in their "Hands" column.
- A match ends after `--match-length` hands (default 100, the server's `max_hands`) **or**
  when only one player has chips left.
- Then a **new match** starts (like the instructor's "Restart match" button) and
  **everyone gets `--stack` chips again**. The benchmark keeps going until `--hands` total hands.
- Profit is measured per hand (stack after - stack before), so it adds up correctly
  across matches. A bust costs at most one starting stack per match.

`--match-length 1` turns this into "fresh stacks every hand": every hand is its own
match, nobody ever sits out, and every player plays every hand.

One small difference: the official engine always gives the first dealer button of a
match to the first player who joined. The simulator moves the first seat to the end of
the list at each new match, so the first button rotates around the table. Everyone
keeps the same neighbours; no seat gets a permanent head start.

## 7. Illegal actions and errors

- **Illegal action**: the bot returned something the engine rejects (for example
  "check" while facing a bet, or a raise that is too small). It is counted under
  **Illegal**, and the reason is printed.
- **Error**: the bot's code raised an exception. It is counted under **Errors**.

In both cases the simulator does what the real server does when no valid action
arrives in time (`server.py`, `_expire_turn`): **check if allowed, otherwise fold**.
On the real server the bot would resend its action until the 5-second timer ran out,
then get the same check/fold.

## 8. Bots cannot see hidden cards

Each bot receives the same state message the server would send it:
`engine.snapshot(player_id)` shows the player's own two cards and shows everyone
else's as `{"rank": "?", "suit": "?", "label": "??"}`. Cards are only revealed at
showdown, and bots are never asked to act at showdown. The message is converted to
JSON text and back (just like going over the network), so the bot gets its own copy
and never gets a reference to the engine. A test checks this on every decision of 100 hands.

## 9. Monte Carlo sample counts (`--sims`)

The bot's real numbers (`N_SIMS_BY_PHASE` in `bot/decision.py`) are 3000 samples
preflop/flop and 2000 on turn/river. That takes about 50-200 ms per decision, which is
fine for a live game. Over 10,000 hands, though, it adds up to hours.

`--sims 200` (the default here) uses 200 samples on every street for every bot that
uses equity (montecarlo, mirror, mirror_loose, mirror_tight, nit). **No bot file is
changed.** The adapter just passes a different `n_sims` to `monte_carlo_equity()`.
Use `--sims production` when you want the real numbers.

Trade-off: an estimate from n samples has a typical error of about `sqrt(p(1-p)/n)`.
At p = 0.5 that is +-3.5% with 200 samples and +-0.9% with 3000. The bot's
fold/call/raise thresholds are 5% apart, so 200 samples is good for fast comparisons,
and `production` is better for final numbers.

## 10. Reproducibility (`--seed`)

There are two sources of randomness, and both are seeded:

- **The deck** uses its own `random.Random(seed)` (see `SeededEngine`). The same seed
  deals the same cards, even if you change `--sims` or the opponents.
- **The bots** (Monte Carlo sampling, random_bot) use Python's global `random`, seeded
  with `random.seed(seed)`.

The same seed and the same options give exactly the same results. If you don't pass
`--seed`, one is picked and printed so you can repeat the run later.

## 11. Known differences from the live server (on purpose)

| Live server | Simulator | Why |
|---|---|---|
| 5 s turn timer, 3 s showdown reveal, 0.5 s between hands | No waiting at all | Speed. Slow decisions are still counted ("Over 5 s"). |
| Slow bot gets auto-checked/folded | Slow bot's action is still used | Keeps runs reproducible. Check "Over 5 s" is 0. |
| Bot may resend after an illegal action | Check/fold right away | Same final result as the server's timeout rule. |
| Shuffle uses global `random` | Shuffle uses a seeded generator | Fair comparisons (section 10). |
| First button of a match: first player who joined | Rotates each match | Fairness (section 6). |

## 12. Running the tests

```powershell
.venv\Scripts\python.exe -m unittest testing.test_simulator -v
```

The tests cover: chip conservation (including a "chaos" bot sending random legal and
illegal actions at 2, 3, 6 and 9 players), no duplicate cards, legal and illegal
actions, the short all-in and only-all-in-opponents rules, folds, ties with an odd
chip, all-ins with uncalled chips returned, side pots, hidden cards, bankrupt players
and match resets, reproducibility, every strategy running without crashing, treys
agreeing with the engine's hand ranking, and the command-line tool and CSV files.

## 13. Files

| File | What it does |
|---|---|
| `testing/simulator.py` | `Simulator` (plays hands on the engine, keeps stats), `SeededEngine`, `PlayerStats`. |
| `testing/adapters.py` | `STRATEGIES` list, `BotPlayer` (runs a bot like `client.py` does), `make_table`. |
| `testing/benchmark.py` | The command-line tool: options, tables, CSV. |
| `testing/test_simulator.py` | Automated tests. |
| `testing/get_engine.py` | Downloads the official engine into `app/` (one-time setup). |
| `app/engine.py` | The official engine (downloaded unchanged, not stored in git; don't edit). |
| `bot/`, `testing/strategies/` | Our bot and the testing opponents (copied unchanged). |

## 14. Adding a new strategy

1. Write `testing/strategies/my_bot.py` with a `choose_action(st, equity)` function.
2. In `testing/adapters.py`, import it and add one line to `STRATEGIES`:
   `"my_bot": (my_bot.choose_action, True),` (use `False` if it ignores equity).
3. `python -m testing.benchmark --hands 1000 --opponents my_bot`

---

# Teaching section: how everything works

This section explains every idea used in this project, from the poker rules to the
Python. Read it top to bottom once, then use it as a reference.

## A. The big picture

```
                     benchmark.py  (reads options, prints tables, writes CSV)
                          |
                          v
                     simulator.py  (the "dealer": runs hands, keeps score)
                      |         \
       asks for actions|          \ applies actions, deals, pays
                      v            v
              adapters.py      app/engine.py   (OFFICIAL rules, unchanged)
                  |
                  v
   bot/state.py -> bot/equity.py -> bot/decision.py or testing/strategies/*.py
   (parse_state)   (Monte Carlo)     (choose_action)
```

On the real server, `adapters.py` is replaced by `bot/client.py` plus a WebSocket, and
`simulator.py` is replaced by `server.py`. Everything else is the same code.

## B. The life of one hand (`Simulator.play_hand`)

1. **Remember everyone's stack** so we can compute profit at the end.
2. **`engine.start_hand()`**: the engine moves the dealer button to the next player with
   chips, shuffles 52 cards, deals 2 to each player (starting left of the button), posts
   the small and big blinds, and sets `current_turn` to the first player to act
   (left of the big blind; heads-up, the button acts first preflop).
3. **Betting loop**: `while engine.phase not in ("WAITING", "SHOWDOWN"): self.play_turn()`.
   The engine itself moves PREFLOP -> FLOP -> TURN -> RIVER when a betting round ends,
   and deals out the rest of the board when everyone is all-in.
4. **Showdown**: if two or more players are left, the engine stops at `SHOWDOWN` so the
   browser can show the cards. We call `engine.finalize_showdown()` to pay out right away.
   If everyone else folded, the engine already paid the last player.
5. **Check chips**: total chips before must equal total chips after, or we stop with an error.
6. **Update stats**: profit = stack after - stack before; "won" if in the winners list.
7. **Match over?** If so, record the match winner and start a fresh engine (section 6).

## C. The life of one decision (`Simulator.play_turn` + `BotPlayer.decide`)

1. `state_for(player)` builds the state message: `engine.snapshot(player)`, with others'
   cards hidden, then `json.loads(json.dumps(...))` to make a private copy.
2. `parse_state(state, player)` (the bot's own code) turns the dictionary into a
   `ParsedState` with handy fields: `hole`, `community`, `pot`, `current_bet`, `me_bet`,
   `me_stack`, `minimum_raise`, `opp_count`, `can_raise`.
3. If the bot uses equity: `monte_carlo_equity(hole, board, opponents, n_sims)`.
4. `choose_action(st, equity)` returns e.g. `("raise", 60)` or `("call", 0)`.
5. Like `client.py`, the amount is only kept for `raise` (as an `int`).
6. `engine.place_action(player, action, amount)` returns `{"ok": True, ...}` or
   `{"ok": False, "error": "..."}`. If not ok, count it and check/fold instead.
7. We time steps 2 to 5 with `time.perf_counter()` to measure decision speed.

## D. Poker rules you need for this project

- **Button (dealer), small blind, big blind.** The button moves one seat left every hand.
  The two players after it post forced bets (10 and 20) so there is something to win.
- **Streets.** Preflop (2 private cards), flop (3 shared cards), turn (1), river (1).
  Before each street one card is "burned" (thrown away face down).
- **`current_bet`** is the amount everyone must match on this street. **`bet`** is what
  you have put in on this street. To call you pay `current_bet - bet`.
- **Check** is only allowed when `bet == current_bet`, meaning nothing more to pay.
- **Raise amounts are totals for the street, not extra chips.** If you have put in 10 and
  "raise 60", you add 50 more. This is the most common bug in student bots.
- **Minimum raise.** A raise must increase `current_bet` by at least `minimum_raise`
  (starts at the big blind, then becomes the size of the last full raise). Example:
  blinds 10/20, someone raises to 60 (+40), so the next raise must be to at least 100.
- **All-in.** There is no "all-in" action. You raise to `bet + stack` (or call short). An
  all-in may be smaller than a full raise.
- **Short all-in doesn't reopen raising.** If you already acted and the only increase
  since then is a short all-in, you may call or fold but not raise again. (Our bot's
  `can_raise` doesn't know this rule; that's its one illegal action in the 1000-hand run.)
- **No raising against only all-in players.** Nobody could call it.
- **Uncalled bet.** If you bet 1000 and the only caller had 50, the extra 950 comes back to you.
- **Side pots.** Pots are split in layers by how much each player put in. Worked example
  (a test does exactly this): stacks 100 / 300 / 1000, all-in.
  - Layer 1: 100 from each of 3 players = 300. Everyone can win it. Best hand (aces) takes it.
  - Layer 2: the next 200 from the 2 players who had it = 400. Only those two can win it.
    Kings beat queens.
  - The 1000-stack player only risked 300 and keeps the other 700.
- **Ties** split the pot. The leftover odd chip goes to the first winner left of the button.

## E. Monte Carlo equity (what `bot/equity.py` does)

"Equity" = the chance you win the pot if everyone shows down, counting a tie as half a win.
Computing it exactly means checking every possible opponent hand and board. That's too
many combinations, so instead we **sample**:

1. Remove your cards and the known board cards from the deck.
2. Many times (`n_sims`): deal random hands to each opponent and random remaining board
   cards, then score everyone with treys (lower treys score = better hand).
3. Equity = (wins + 0.5 x ties) / n_sims.

More samples means a more accurate answer but more time. The typical error is about
`sqrt(p(1-p)/n)`: for p = 0.5, n = 200 gives +-3.5%, and n = 3000 gives +-0.9%.

**Pot odds** (in `choose_action`): if you must pay `to_call` to win a pot of `pot`, you need
equity of at least `to_call / (pot + to_call)` to break even. The bot folds when
equity is more than 5% below that, calls when it's close, and raises when it's well above.

A test confirms that treys (the bot's evaluator) ranks hands exactly the same as the
official engine's evaluator on 3000 random showdowns. If they disagreed, the bot's equity
numbers would be wrong about the real game.

## F. Python ideas used in this code

| Idea | Where | What it means |
|---|---|---|
| Modules and packages | `testing/__init__.py`, `python -m testing.benchmark` | A folder with `.py` files is a package. `-m` runs a module from the project root so imports work. |
| Classes and `__init__` | `PlayerStats`, `Simulator`, `BotPlayer` | A class bundles data (`self.hands_won`) with functions (`win_rate()`). `__init__` runs when you create one. |
| Inheritance | `class SeededEngine(PokerEngine)` | SeededEngine gets every method of PokerEngine and replaces just one, `_build_deck`. `super().__init__(...)` runs the parent's setup. |
| Functions as values | `STRATEGIES = {"nit": (nit.choose_action, True)}` | A function can be stored in a dict and called later: `self.choose_action(st, equity)`. |
| Dictionaries | `self.stats[player_id]` | Look up data by a key (here, the player id). |
| `try` / `except` | `play_turn` | If the bot's code crashes, we catch the error, count it, and keep going instead of stopping the whole run. |
| JSON round trip | `state_for` | `json.dumps` turns a dict into text and `json.loads` turns it back: a full, independent copy. |
| Random generators and seeds | `random.Random(seed)`, `random.seed(seed)` | Computers make "random" numbers from a starting number (the seed). The same seed gives the same sequence. |
| Timing | `time.perf_counter()` | A precise clock. End minus start = seconds taken. |
| `argparse` | `benchmark.parse_args` | Turns `--hands 1000` on the command line into `args.hands == 1000`, and makes `--help` for free. |
| `csv.DictWriter` | `benchmark.write_summary_csv` | Writes one CSV row from a dict whose keys are the column names. |
| f-strings and formatting | `f"{value:>9.1f}"` | `>9` = right-align in 9 characters; `.1f` = 1 decimal place; `+` = always show the sign. |
| `unittest` | `test_simulator.py` | Each `test_...` method is one check. `assertEqual(a, b)` fails the test if a != b. `subTest` runs the same check for several inputs. |
| Virtual environment | `.venv` | A private copy of Python for this project, so installing `treys` doesn't affect other projects. |

## G. Reading results like a scientist

- **Poker has huge luck (variance).** Even 10,000 hands gives a noisy estimate. A bot can
  lose 100 hands in a row with good decisions. Look at bb/100 over many hands, not Win %.
- **Change one thing at a time.** Keep the same `--seed`, change one setting (opponents,
  `--sims`, a threshold in a strategy), and compare. The same seed deals the same cards.
- **Try several seeds.** If a change helps with seeds 1, 2, 3, 4 and 5, it's probably real.
  If it helps with one seed and hurts with another, it's probably luck.
- **Watch Illegal and Over 5 s.** In class those turn into automatic folds.
- **Match mode vs fresh stacks.** With a maniac at the table, players bust often and sit
  out, so the hero plays fewer hands. `--match-length 1` gives every player every hand.

## H. Ideas to try next

1. Run `--vs-each --opponents all` to see which opponent style our bot handles worst.
2. Compare `--sims 200` against `--sims production` with the same seed: do results change?
3. Teach the bot the "short all-in doesn't reopen raising" rule to get Illegal to 0.
4. Open `results/hands.csv` in Excel and plot cumulative profit per player.
5. Copy `bot/decision.py`'s thresholds into a new strategy, tweak them, add it to
   `STRATEGIES`, and benchmark it against the original.
