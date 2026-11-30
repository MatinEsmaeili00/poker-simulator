"""
Benchmark: play many hands on the official engine and print a results table.

Run from the repo root (the folder that contains bot/, app/ and testing/):

    python -m testing.benchmark --hands 10000 --seed 42
    python -m testing.benchmark --hands 1000 --opponents maniac              (hero vs 5 maniacs)
    python -m testing.benchmark --hands 1000 --opponents nit,maniac,random_bot
    python -m testing.benchmark --hands 1000 --vs-each --opponents all        (one table per opponent type)
    python -m testing.benchmark --hands 1000 --sims production               (the bot's real sample counts)
    python -m testing.benchmark --hands 1000 --csv results/summary.csv --hand-csv results/hands.csv
    python -m testing.benchmark --list                                       (show strategy names)

Run  python -m testing.benchmark --help  for every option.
"""

import argparse
import csv
import os
import random
import time

from testing.adapters import STRATEGIES, make_table
from testing.simulator import TURN_TIMEOUT_SECONDS, Simulator

DEFAULT_OPPONENTS = "calling_station,maniac,nit,random_bot,mirror"
DEFAULT_SIMS = "200"


# ---------------------------------------------------------------- command line

def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Benchmark our Monte Carlo poker bot against the testing opponents, "
                    "using the official server's PokerEngine (no networking).")
    parser.add_argument("--hands", type=int, default=1000,
                        help="number of hands to play per table (default 1000)")
    parser.add_argument("--seed", type=int, default=None,
                        help="random seed; the same seed repeats a run exactly (default: random, printed)")
    parser.add_argument("--players", type=int, default=6,
                        help="players at the table, 2 to 20 (default 6)")
    parser.add_argument("--stack", type=int, default=1000,
                        help="starting chips per player (default 1000)")
    parser.add_argument("--small-blind", type=int, default=10, help="small blind (default 10)")
    parser.add_argument("--big-blind", type=int, default=20, help="big blind (default 20)")
    parser.add_argument("--match-length", type=int, default=100,
                        help="hands per match before everyone's chips reset (default 100, like the "
                             "server's max_hands). 1 = fresh stacks every hand")
    parser.add_argument("--hero", default="montecarlo",
                        help="strategy in seat 1, the bot being tested (default montecarlo)")
    parser.add_argument("--opponents", default=DEFAULT_OPPONENTS,
                        help="comma-separated strategy names that fill the other seats in order. "
                             "One name = every opponent seat uses it. 'all' = every strategy except "
                             f"the hero. (default {DEFAULT_OPPONENTS})")
    parser.add_argument("--vs-each", action="store_true",
                        help="play a separate table against each opponent type in --opponents")
    parser.add_argument("--sims", default=DEFAULT_SIMS,
                        help="Monte Carlo samples per decision for bots that use equity, or "
                             "'production' for the bot's real per-street numbers "
                             f"(default {DEFAULT_SIMS})")
    parser.add_argument("--csv", help="save one summary row per player to this CSV file")
    parser.add_argument("--hand-csv", help="save one row per player per hand to this CSV file")
    parser.add_argument("--list", action="store_true", help="list the strategy names and exit")
    parser.add_argument("--quiet", action="store_true", help="only print the final tables")
    return parser.parse_args(argv)


def check_args(args):
    """Stop with a clear message if an option makes no sense."""
    if args.hands < 1:
        raise SystemExit("--hands must be at least 1")
    if not 2 <= args.players <= 20:
        raise SystemExit("--players must be between 2 and 20 (the engine's limit is 20)")
    if args.stack < 1 or args.small_blind < 1 or args.big_blind < 1:
        raise SystemExit("--stack and the blinds must be positive")
    if args.small_blind > args.big_blind:
        raise SystemExit("--small-blind cannot be bigger than --big-blind")
    if args.match_length < 1:
        raise SystemExit("--match-length must be at least 1")
    if args.hero not in STRATEGIES:
        raise SystemExit(f"Unknown --hero '{args.hero}'. Use --list to see the names.")


def read_sims(text):
    """'production' -> None (use bot/decision.py's numbers); '200' -> 200."""
    if text == "production":
        return None
    try:
        sims = int(text)
    except ValueError:
        raise SystemExit("--sims must be a whole number or 'production'")
    if sims < 1:
        raise SystemExit("--sims must be at least 1")
    return sims


def read_opponents(text, hero):
    """'nit,maniac' -> ['nit', 'maniac'];  'all' -> every strategy except the hero."""
    if text == "all":
        return [name for name in STRATEGIES if name != hero]
    names = [name.strip() for name in text.split(",") if name.strip()]
    for name in names:
        if name not in STRATEGIES:
            raise SystemExit(f"Unknown opponent '{name}'. Use --list to see the names.")
    if not names:
        raise SystemExit("--opponents needs at least one strategy name")
    return names


# ----------------------------------------------------------------- one table

def run_table(args, opponents, seed, sims, label, hand_writer):
    """Build one table, play args.hands hands on it, and return the results."""
    bots = make_table(args.hero, opponents, args.players, sims)
    sim = Simulator(bots, starting_stack=args.stack, small_blind=args.small_blind,
                    big_blind=args.big_blind, match_length=args.match_length, seed=seed)

    if not args.quiet:
        print(f"\n=== {label} ===")
        print("Seats: " + ", ".join(bot.player_id for bot in bots))

    progress_every = max(1, args.hands // 10)
    start = time.perf_counter()
    for hand_index in range(1, args.hands + 1):
        record = sim.play_hand()
        if hand_writer is not None:
            write_hand_rows(hand_writer, label, record, sim)
        if not args.quiet and hand_index % progress_every == 0:
            elapsed = time.perf_counter() - start
            print(f"  {hand_index}/{args.hands} hands  ({elapsed:.1f} s)", flush=True)
    seconds = time.perf_counter() - start

    return {"label": label, "sim": sim, "seconds": seconds, "hero_id": bots[0].player_id}


def write_hand_rows(writer, label, record, sim):
    """One CSV row per player who was dealt into this hand."""
    for player_id, profit in record["profits"].items():
        writer.writerow({
            "table": label,
            "hand": record["hand"],
            "match": record["match"],
            "hand_in_match": record["hand_in_match"],
            "player": player_id,
            "strategy": sim.stats[player_id].strategy_name,
            "profit": profit,
            "won": player_id in record["winners"],
            "showdown": record["showdown"],
            "pot": record["pot"],
            "board": record["board"],
        })


# ------------------------------------------------------------------- printing

def print_results(result, args):
    sim = result["sim"]
    seconds = result["seconds"]
    big_blind = args.big_blind

    print(f"\n--- Results: {result['label']} ---")
    print(f"{'Player':<22}{'Hands':>7}{'Won':>7}{'Win %':>8}{'Net chips':>11}"
          f"{'Chips/hand':>12}{'bb/100':>9}{'Matches won':>13}{'Busts':>7}")
    for stats in sim.stats.values():
        name = stats.player_id + (" *" if stats.player_id == result["hero_id"] else "")
        print(f"{name:<22}{stats.hands_played:>7}{stats.hands_won:>7}"
              f"{stats.win_rate() * 100:>7.1f}%{stats.net_profit:>+11}"
              f"{stats.profit_per_hand():>+12.2f}{stats.bb_per_100(big_blind):>+9.1f}"
              f"{stats.matches_won:>13}{stats.busts:>7}")
    print("  * = hero (the bot being tested)")

    print(f"\n{'Player':<22}{'Decisions':>10}{'Illegal':>9}{'Errors':>8}"
          f"{'Avg ms':>9}{'Max ms':>9}{'Over ' + str(int(TURN_TIMEOUT_SECONDS)) + ' s':>9}")
    for stats in sim.stats.values():
        print(f"{stats.player_id:<22}{stats.decisions:>10}{stats.illegal_actions:>9}"
              f"{stats.errors:>8}{stats.avg_decision_ms():>9.1f}"
              f"{stats.max_decision_time * 1000:>9.1f}{stats.slow_decisions:>9}")

    total_profit = sum(stats.net_profit for stats in sim.stats.values())
    print(f"\nHands: {sim.hands_played}   Matches finished: {sim.matches_finished}   "
          f"Time: {seconds:.1f} s   Hands/sec: {sim.hands_played / seconds:.1f}")
    print(f"Chip check: all profits add up to {total_profit} (must be 0)")

    if sim.problem_counts:
        print("\nIllegal actions / errors (count, player, reason):")
        for (player_id, message), count in sim.problem_counts.items():
            print(f"  {count:>6}  {player_id:<22} {message}")


def print_vs_each_summary(results, args):
    print("\n=== Hero against each opponent type ===")
    print(f"{'Opponents':<18}{'Hands':>7}{'Won':>7}{'Win %':>8}{'Net chips':>11}"
          f"{'Chips/hand':>12}{'bb/100':>9}{'Illegal':>9}{'Errors':>8}{'Seconds':>9}")
    for result in results:
        hero = result["sim"].stats[result["hero_id"]]
        print(f"{result['opponent']:<18}{hero.hands_played:>7}{hero.hands_won:>7}"
              f"{hero.win_rate() * 100:>7.1f}%{hero.net_profit:>+11}"
              f"{hero.profit_per_hand():>+12.2f}{hero.bb_per_100(args.big_blind):>+9.1f}"
              f"{hero.illegal_actions:>9}{hero.errors:>8}{result['seconds']:>9.1f}")


# ------------------------------------------------------------------------ CSV

SUMMARY_COLUMNS = [
    "table", "seat", "player", "strategy", "is_hero",
    "hands_played", "hands_won", "win_rate", "net_profit", "profit_per_hand", "bb_per_100",
    "matches_won", "busts", "decisions", "illegal_actions", "errors",
    "avg_decision_ms", "max_decision_ms", "slow_decisions",
    "total_hands", "matches_finished", "seconds", "hands_per_second",
    "seed", "sims", "players", "stack", "small_blind", "big_blind", "match_length",
]

HAND_COLUMNS = ["table", "hand", "match", "hand_in_match", "player", "strategy",
                "profit", "won", "showdown", "pot", "board"]


def open_csv(path, columns):
    """Open a CSV file for writing (creating its folder if needed) and write the header."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    file = open(path, "w", newline="", encoding="utf-8")
    writer = csv.DictWriter(file, fieldnames=columns)
    writer.writeheader()
    return file, writer


def write_summary_csv(path, results, args, seed):
    file, writer = open_csv(path, SUMMARY_COLUMNS)
    with file:
        for result in results:
            sim = result["sim"]
            for seat, stats in enumerate(sim.stats.values(), start=1):
                writer.writerow({
                    "table": result["label"],
                    "seat": seat,
                    "player": stats.player_id,
                    "strategy": stats.strategy_name,
                    "is_hero": stats.player_id == result["hero_id"],
                    "hands_played": stats.hands_played,
                    "hands_won": stats.hands_won,
                    "win_rate": round(stats.win_rate(), 4),
                    "net_profit": stats.net_profit,
                    "profit_per_hand": round(stats.profit_per_hand(), 3),
                    "bb_per_100": round(stats.bb_per_100(args.big_blind), 2),
                    "matches_won": stats.matches_won,
                    "busts": stats.busts,
                    "decisions": stats.decisions,
                    "illegal_actions": stats.illegal_actions,
                    "errors": stats.errors,
                    "avg_decision_ms": round(stats.avg_decision_ms(), 2),
                    "max_decision_ms": round(stats.max_decision_time * 1000, 2),
                    "slow_decisions": stats.slow_decisions,
                    "total_hands": sim.hands_played,
                    "matches_finished": sim.matches_finished,
                    "seconds": round(result["seconds"], 2),
                    "hands_per_second": round(sim.hands_played / result["seconds"], 2),
                    "seed": seed,
                    "sims": args.sims,
                    "players": args.players,
                    "stack": args.stack,
                    "small_blind": args.small_blind,
                    "big_blind": args.big_blind,
                    "match_length": args.match_length,
                })


# ----------------------------------------------------------------------- main

def main(argv=None):
    args = parse_args(argv)

    if args.list:
        print("Strategies you can use with --hero and --opponents:")
        for name, (_, uses_equity) in STRATEGIES.items():
            note = "uses Monte Carlo equity" if uses_equity else "ignores equity"
            print(f"  {name:<16} ({note})")
        return []

    check_args(args)
    sims = read_sims(args.sims)
    opponents = read_opponents(args.opponents, args.hero)

    seed = args.seed
    if seed is None:
        seed = random.randrange(1_000_000)

    sims_text = "bot's own per-street numbers" if sims is None else f"{sims} per decision"
    print("Poker benchmark (official PokerEngine, no networking)")
    print(f"  hands per table: {args.hands}   seed: {seed}   players: {args.players}   "
          f"stack: {args.stack}   blinds: {args.small_blind}/{args.big_blind}")
    print(f"  match length: {args.match_length} hands   Monte Carlo samples: {sims_text}")
    if args.seed is None:
        print(f"  (no --seed given; use --seed {seed} to repeat this exact run)")

    # Which tables to play: one mixed table, or one table per opponent type.
    tables = []
    if args.vs_each:
        for name in opponents:
            tables.append((name, [name], f"{args.hero} vs {name}"))
    else:
        tables.append((",".join(opponents), opponents, f"{args.hero} vs {', '.join(opponents)}"))

    hand_file, hand_writer = None, None
    if args.hand_csv:
        hand_file, hand_writer = open_csv(args.hand_csv, HAND_COLUMNS)

    results = []
    try:
        for opponent_label, table_opponents, label in tables:
            result = run_table(args, table_opponents, seed, sims, label, hand_writer)
            result["opponent"] = opponent_label
            results.append(result)
            print_results(result, args)
    finally:
        if hand_file is not None:
            hand_file.close()

    if args.vs_each:
        print_vs_each_summary(results, args)

    if args.csv:
        write_summary_csv(args.csv, results, args, seed)
        print(f"\nSaved summary CSV: {args.csv}")
    if args.hand_csv:
        print(f"Saved per-hand CSV: {args.hand_csv}")

    return results


if __name__ == "__main__":
    main()
