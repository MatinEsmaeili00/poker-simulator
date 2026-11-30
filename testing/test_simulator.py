"""
Tests for the offline simulator.

Run from the repo root:
    python -m unittest testing.test_simulator -v

Uses only Python's built-in unittest module (nothing extra to install).

Many tests "rig" the deck so we know exactly who wins. The engine asks
self._build_deck() for a shuffled deck at the start of every hand; we replace
that function with one that returns our chosen deck. The official server's own
tests use the same trick (game._build_deck = lambda: deck.copy()).
"""

import contextlib
import copy
import io
import os
import random
import tempfile
import unittest

from treys import Evaluator

# Import the simulator first: if app/engine.py is missing, it explains how to get it.
from testing.simulator import SeededEngine, Simulator
from app.engine import Card, Suit
from bot.cards import to_int, to_treys
from bot.decision import N_SIMS_BY_PHASE
from bot.state import parse_state
from testing import benchmark
from testing.adapters import STRATEGIES, BotPlayer, make_bot, make_table


# --------------------------------------------------------------------- helpers

def cards(text):
    """'As Kd 7h' -> list of engine Card objects. Ranks 2-9,T,J,Q,K,A; suits h,d,c,s."""
    suits = {"h": Suit.HEARTS, "d": Suit.DIAMONDS, "c": Suit.CLUBS, "s": Suit.SPADES}
    ranks = {"2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9,
             "T": 10, "J": 11, "Q": 12, "K": 13, "A": 14}
    return [Card(ranks[token[0]], suits[token[1]]) for token in text.split()]


def full_deck():
    return [Card(rank, suit) for suit in Suit for rank in range(2, 15)]


def rig_next_hand(sim, holes, board):
    """
    Make the next hand deal exactly these cards.
    holes: {player_id: "As Ah"} for every player who has chips
    board: "2c 7d 9h Js 3s"

    The engine deals with deck.pop() (from the END of the list): two passes around
    the table starting left of the dealer button, then burn + 3 flop cards,
    burn + turn, burn + river. We build the list of cards in the order they will
    be drawn, then reverse it and put it at the end of the deck.
    """
    engine = sim.engine
    # Who gets the button next hand (same rule as engine.start_hand)
    with_chips = [pid for pid in engine.player_order if engine.players[pid].stack > 0]
    next_dealer = engine._next_matching(engine.dealer_index, lambda pid: pid in with_chips)
    dealer_index = engine.player_order.index(next_dealer)
    seats = engine.player_order[dealer_index + 1:] + engine.player_order[:dealer_index + 1]
    deal_order = [pid for pid in seats if pid in with_chips]
    assert sorted(deal_order) == sorted(holes), "give hole cards for every player with chips"

    draws = []
    for card_number in range(2):
        for pid in deal_order:
            draws.append(cards(holes[pid])[card_number])
    board_cards = cards(board)
    spare = [c for c in full_deck() if c not in draws and c not in board_cards]
    burn1, burn2, burn3 = spare.pop(), spare.pop(), spare.pop()
    draws += [burn1] + board_cards[:3] + [burn2, board_cards[3], burn3, board_cards[4]]
    deck = spare + list(reversed(draws))
    engine._build_deck = lambda: list(deck)


def scripted_bot(player_id, choose_action):
    """A test-only seat that plays a small function we write in the test."""
    return BotPlayer(player_id, "test", choose_action, uses_equity=False)


def always(action, amount=0):
    """Strategy that always returns the same action."""
    def choose_action(st, equity):
        return (action, amount)
    return choose_action


def named(player_id, strategy_name):
    """One of the real strategies from testing/strategies (equity bots use 30 samples to be fast)."""
    return make_bot(player_id, strategy_name, sims=30)


# --------------------------------------------------------------- chip counting

class TestChipConservation(unittest.TestCase):

    def test_mixed_table_never_creates_or_destroys_chips(self):
        bots = make_table("montecarlo", ["calling_station", "maniac", "nit", "random_bot", "mirror"], 6, sims=30)
        sim = Simulator(bots, seed=1)
        for _ in range(300):
            match_before = sim.match_number
            sim.play_hand()   # play_hand itself raises an error if chips change
            if sim.match_number == match_before:
                total = sum(p.stack for p in sim.engine.players.values())
                self.assertEqual(total, 6 * 1000)
        self.assertEqual(sum(s.net_profit for s in sim.stats.values()), 0)

    def test_random_legal_and_illegal_actions_keep_chips(self):
        # A "chaos" bot that sends random actions, many of them illegal.
        chaos_rng = random.Random(99)

        def chaos(st, equity):
            choice = chaos_rng.choice(["fold", "check", "call", "raise", "bet", "all-in"])
            amount = chaos_rng.randint(0, 2 * (st.me_bet + st.me_stack) + 1)
            return (choice, amount)

        for players in (2, 3, 6, 9):
            with self.subTest(players=players):
                bots = [scripted_bot(f"C{i}", chaos) for i in range(players)]
                sim = Simulator(bots, starting_stack=200, seed=players, match_length=50)
                sim.run(200)
                self.assertEqual(sum(s.net_profit for s in sim.stats.values()), 0)
                self.assertGreater(sum(s.illegal_actions for s in sim.stats.values()), 0)


# ------------------------------------------------------------------- the deck

class TestCards(unittest.TestCase):

    def test_no_duplicate_cards_are_dealt(self):
        bots = make_table("montecarlo", ["calling_station", "maniac", "nit", "random_bot"], 6, sims=30)
        sim = Simulator(bots, seed=5)
        for _ in range(300):
            engine = sim.engine          # keep it: a new match may replace sim.engine
            sim.play_hand()
            seen = list(engine.community_cards) + list(engine.deck)
            for player in engine.players.values():
                seen += player.hole_cards
            # One card is burned before the flop, the turn and the river.
            burned = {0: 0, 3: 1, 4: 2, 5: 3}[len(engine.community_cards)]
            self.assertEqual(len(seen), len(set(seen)), "a card was dealt twice")
            self.assertEqual(len(seen) + burned, 52)

    def test_treys_ranks_hands_the_same_way_as_the_official_engine(self):
        # The bot estimates equity with treys; the engine decides real showdowns with
        # its own evaluator. If they disagreed, the bot's equity would be wrong.
        evaluator = Evaluator()
        rng = random.Random(2024)

        def treys_score(hole, board):
            to_t = [to_treys(to_int(card.to_dict())) for card in hole + board]
            return evaluator.evaluate(to_t[2:], to_t[:2])   # lower is better in treys

        for _ in range(3000):
            deal = rng.sample(full_deck(), 9)
            board, hole_a, hole_b = deal[:5], deal[5:7], deal[7:]
            engine_a = SeededEngine.evaluate_best_hand(hole_a + board)
            engine_b = SeededEngine.evaluate_best_hand(hole_b + board)
            treys_a, treys_b = treys_score(hole_a, board), treys_score(hole_b, board)
            engine_says = (engine_a > engine_b) - (engine_a < engine_b)   # 1, 0 or -1
            treys_says = (treys_a < treys_b) - (treys_a > treys_b)
            self.assertEqual(engine_says, treys_says, f"{hole_a} vs {hole_b} on {board}")


# ---------------------------------------------------------- hidden information

class TestHiddenCards(unittest.TestCase):

    def test_bots_never_see_opponents_hole_cards(self):
        seen_states = []

        def spy(st, equity):
            seen_states.append((st.player_id, st))
            return ("check", 0) if st.me_bet == st.current_bet else ("call", 0)

        bots = [scripted_bot(f"S{i}", spy) for i in range(6)]
        sim = Simulator(bots, seed=11)
        sim.run(100)
        self.assertGreater(len(seen_states), 500)
        for player_id, st in seen_states:
            self.assertEqual(len(st.hole), 2, "a bot must see its own two cards")
            for player in st.players_raw:
                if player["id"] == player_id:
                    continue
                for card in player["hole_cards"]:
                    self.assertEqual(card, {"rank": "?", "suit": "?", "label": "??"})

    def test_bot_gets_a_copy_and_cannot_change_the_engine(self):
        sim = Simulator([named("A", "calling_station"), named("B", "calling_station")], seed=3)
        sim.engine.start_hand()
        state = sim.state_for(sim.engine.current_turn)
        for player in state["players"]:
            player["stack"] = 999999
        state["last_action"]["type"] = "hacked"     # without the JSON copy this would reach the engine
        self.assertTrue(all(p.stack < 1000 for p in sim.engine.players.values()))
        self.assertEqual(sim.engine.last_action["type"], "deal")

    def test_state_has_the_same_fields_as_the_server_message(self):
        sim = Simulator([named("A", "calling_station"), named("B", "calling_station")], seed=3)
        sim.engine.start_hand()
        state = sim.state_for("A")
        # Fields documented in the official server README, "Game state" section.
        for field in ["phase", "starting_stack", "max_hands", "hands_completed", "match_complete",
                      "current_turn", "pot", "current_bet", "minimum_raise", "small_blind",
                      "big_blind", "dealer", "small_blind_player", "big_blind_player",
                      "community_cards", "players", "last_action", "can_start", "running",
                      "paused", "speed"]:
            self.assertIn(field, state)
        for field in ["id", "name", "stack", "bet", "folded", "all_in", "connected", "hole_cards"]:
            self.assertIn(field, state["players"][0])


# ------------------------------------------------------------ betting actions

class TestLegalAndIllegalActions(unittest.TestCase):
    """These check the official engine's rules that the simulator relies on."""

    def new_engine(self, stacks):
        engine = SeededEngine(random.Random(0), 1000, 10, 20, 100)
        for index, stack in enumerate(stacks, start=1):
            engine.add_player(f"p{index}", f"p{index}")
            engine.players[f"p{index}"].stack = stack
        engine.start_hand()
        return engine

    def test_illegal_actions_are_rejected_and_change_nothing(self):
        # 3 players: p1 dealer, p2 small blind, p3 big blind; p1 acts first, facing 20.
        illegal = [
            ("check", 0),        # cannot check while facing a bet
            ("raise", 39),       # minimum raise is to 40 (20 + 20)
            ("raise", 1001),     # more chips than p1 has
            ("bet", 40),         # "bet" only opens; there is already a bet
            ("call", 10),        # call/check/fold must not send an amount
            ("fold", 1),
            ("raise", 40.5),     # amounts must be whole numbers
            ("raise", -1),
            ("all-in", 0),       # there is no "all-in" action; raise to your max instead
            (None, 0),
        ]
        for action, amount in illegal:
            with self.subTest(action=action, amount=amount):
                engine = self.new_engine([1000, 1000, 1000])
                before = (copy.deepcopy(engine.players), engine.snapshot(), list(engine.deck))
                result = engine.place_action("p1", action, amount)
                self.assertFalse(result["ok"])
                self.assertEqual(before, (engine.players, engine.snapshot(), engine.deck))

    def test_legal_actions_are_accepted(self):
        for action, amount in [("fold", 0), ("call", 0), ("raise", 40), ("raise", 1000)]:
            with self.subTest(action=action, amount=amount):
                engine = self.new_engine([1000, 1000, 1000])
                self.assertTrue(engine.place_action("p1", action, amount)["ok"])

    def test_out_of_turn_action_is_rejected(self):
        engine = self.new_engine([1000, 1000, 1000])
        self.assertEqual(engine.current_turn, "p1")
        self.assertFalse(engine.place_action("p2", "call")["ok"])

    def test_raise_amount_is_the_total_for_the_street(self):
        engine = self.new_engine([1000, 1000, 1000])
        engine.place_action("p1", "raise", 60)            # p1 puts in 60 total
        self.assertEqual(engine.players["p1"].bet, 60)
        self.assertEqual(engine.minimum_raise, 40)        # the raise was +40
        self.assertFalse(engine.place_action("p2", "raise", 80)["ok"])   # +20 is too small
        self.assertTrue(engine.place_action("p2", "raise", 100)["ok"])   # +40 is enough

    def test_short_all_in_does_not_reopen_raising(self):
        # p3 (big blind) has only 30 chips. p1 and p2 just call 20, then p3 goes
        # all-in to 30 (+10, less than a full raise). p1 may call but not re-raise.
        engine = self.new_engine([1000, 1000, 30])
        self.assertTrue(engine.place_action("p1", "call")["ok"])
        self.assertTrue(engine.place_action("p2", "call")["ok"])
        self.assertTrue(engine.place_action("p3", "raise", 30)["ok"])
        result = engine.place_action("p1", "raise", 100)
        self.assertEqual(result["error"], "A short all-in did not reopen raising")
        self.assertTrue(engine.place_action("p1", "call")["ok"])

    def test_cannot_raise_against_only_all_in_opponents(self):
        engine = self.new_engine([40, 1000])            # heads-up; p1 has only 40
        self.assertTrue(engine.place_action("p1", "raise", 40)["ok"])   # p1 all-in
        result = engine.place_action("p2", "raise", 100)
        self.assertEqual(result["error"], "Cannot bet or raise against only all-in opponents")
        self.assertTrue(engine.place_action("p2", "call")["ok"])

    def test_heads_up_dealer_posts_small_blind_and_acts_first(self):
        engine = self.new_engine([1000, 1000])
        self.assertEqual(engine.dealer, "p1")
        self.assertEqual(engine.players["p1"].bet, 10)
        self.assertEqual(engine.players["p2"].bet, 20)
        self.assertEqual(engine.current_turn, "p1")       # dealer acts first preflop
        engine.place_action("p1", "call")
        engine.place_action("p2", "check")
        self.assertEqual(engine.phase, "FLOP")
        self.assertEqual(engine.current_turn, "p2")       # big blind acts first after the flop


class TestSimulatorHandlesBadActions(unittest.TestCase):

    def test_illegal_action_is_counted_and_replaced_by_fold_or_check(self):
        # The dealer (first to act heads-up) always says "check", which is illegal
        # while facing the big blind -> counted, then folded like a server timeout.
        sim = Simulator([scripted_bot("A", always("check")), named("B", "calling_station")], seed=1)
        record = sim.play_hand()
        self.assertEqual(sim.stats["A"].illegal_actions, 1)
        self.assertEqual(record["winners"], ["B"])
        self.assertEqual(record["profits"], {"A": -10, "B": 10})

    def test_too_small_raise_falls_back_to_check(self):
        # B (big blind) gets a free check after A calls, but tries an illegal raise to 25.
        sim = Simulator([named("A", "calling_station"), scripted_bot("B", always("raise", 25))], seed=1)
        record = sim.play_hand()
        self.assertEqual(sim.stats["B"].illegal_actions, 1)   # only preflop; after the flop 25 is a legal bet
        self.assertEqual(sim.stats["B"].errors, 0)
        self.assertNotEqual(record["board"], "")              # B checked (did not fold), so the flop came

    def test_crashing_bot_is_counted_as_error(self):
        def broken(st, equity):
            raise ValueError("bug in bot")

        sim = Simulator([scripted_bot("A", broken), named("B", "calling_station")], seed=1)
        sim.play_hand()
        self.assertEqual(sim.stats["A"].errors, 1)
        self.assertEqual(sim.stats["A"].illegal_actions, 0)


# ------------------------------------------------ folds, ties, all-ins, side pots

class TestHandOutcomes(unittest.TestCase):

    def test_everyone_folds_to_the_big_blind(self):
        # p1 dealer, p2 small blind, p3 big blind. fold_bot folds whenever it faces a bet.
        sim = Simulator([named("p1", "fold_bot"), named("p2", "fold_bot"), named("p3", "fold_bot")], seed=1)
        record = sim.play_hand()
        self.assertEqual(record["winners"], ["p3"])
        self.assertEqual(record["profits"], {"p1": 0, "p2": -10, "p3": 10})
        self.assertFalse(record["showdown"])
        self.assertEqual(record["board"], "")            # no cards dealt after everyone folded

    def test_tie_splits_the_pot_and_odd_chip_goes_left_of_the_button(self):
        # Blinds 5/10. p2 (small blind) folds 5 chips. p1 and p3 both play the
        # royal flush on the board, so they split 25 chips: 12 and 13. The odd chip
        # goes to the first winner left of the button (p1 is the button, so p3).
        sim = Simulator([named("p1", "calling_station"), named("p2", "fold_bot"),
                         named("p3", "calling_station")], small_blind=5, big_blind=10, seed=1)
        rig_next_hand(sim, {"p1": "2c 3d", "p2": "4c 5d", "p3": "6c 7d"}, "Ah Kh Qh Jh Th")
        record = sim.play_hand()
        self.assertTrue(record["showdown"])
        self.assertEqual(sorted(record["winners"]), ["p1", "p3"])
        self.assertEqual(record["profits"], {"p1": 2, "p2": -5, "p3": 3})

    def test_all_in_call_returns_uncalled_chips_and_runs_out_the_board(self):
        # p1 (maniac, 1000 chips) shoves; p2 (50 chips) calls all-in and wins.
        # p1's extra 950 was never called, so it goes back to p1.
        sim = Simulator([named("p1", "maniac"), named("p2", "calling_station")], seed=1)
        sim.engine.players["p2"].stack = 50
        rig_next_hand(sim, {"p1": "7c 2d", "p2": "As Ah"}, "Kd 9s 5h 4c 3s")
        record = sim.play_hand()
        self.assertEqual(len(record["board"].split()), 5)
        self.assertEqual(record["pot"], 100)
        self.assertEqual(record["profits"], {"p1": -50, "p2": 50})
        self.assertEqual(sim.engine.players["p1"].stack, 950)

    def test_side_pots_are_paid_correctly(self):
        # Stacks 100 / 300 / 1000. p1 and p2 shove, p3 calls 300.
        #   main pot  = 100 x 3 = 300 -> p1 (aces)
        #   side pot  = 200 x 2 = 400 -> p2 (kings beat p3's queens)
        #   p3 keeps the 700 chips it never put in.
        sim = Simulator([named("p1", "maniac"), named("p2", "maniac"),
                         named("p3", "calling_station")], seed=1)
        sim.engine.players["p1"].stack = 100
        sim.engine.players["p2"].stack = 300
        rig_next_hand(sim, {"p1": "As Ah", "p2": "Ks Kh", "p3": "Qs Qh"}, "2c 7d 9h Js 3s")
        record = sim.play_hand()
        self.assertEqual(record["pot"], 700)
        self.assertEqual(record["profits"], {"p1": 200, "p2": 100, "p3": -300})
        stacks = {pid: p.stack for pid, p in sim.engine.players.items()}
        self.assertEqual(stacks, {"p1": 300, "p2": 400, "p3": 700})


# ------------------------------------------------- bankrupt players and resets

class TestBankruptcyAndResets(unittest.TestCase):

    def test_busted_players_sit_out_and_matches_reset_stacks(self):
        bots = make_table("maniac", ["calling_station", "maniac", "random_bot"], 4, sims=30)
        sim = Simulator(bots, starting_stack=200, match_length=40, seed=8)
        resets = 0
        for _ in range(300):
            engine = sim.engine
            stacks_before = {pid: p.stack for pid, p in engine.players.items()}
            record = sim.play_hand()
            for pid, stack in stacks_before.items():
                if stack == 0:
                    self.assertNotIn(pid, record["profits"], "a busted player was dealt in")
            if sim.engine is not engine:      # the match ended -> new match
                resets += 1
                still_has_chips = sum(p.stack > 0 for p in engine.players.values())
                self.assertTrue(record["hand_in_match"] == 40 or still_has_chips == 1)
                for player in sim.engine.players.values():
                    self.assertEqual(player.stack, 200)
        self.assertGreater(resets, 0)
        self.assertEqual(resets, sim.matches_finished)

    def test_match_length_one_means_fresh_stacks_every_hand(self):
        sim = Simulator([named("A", "maniac"), named("B", "calling_station")], match_length=1, seed=2)
        for _ in range(20):
            record = sim.play_hand()
            self.assertEqual(record["hand_in_match"], 1)
            self.assertTrue(all(p.stack == 1000 for p in sim.engine.players.values()))

    def test_first_dealer_button_moves_each_match(self):
        sim = Simulator([named(f"p{i}", "fold_bot") for i in range(1, 4)], match_length=1, seed=2)
        dealers = []
        for _ in range(6):
            engine = sim.engine
            sim.play_hand()
            dealers.append(engine.dealer)
        self.assertEqual(dealers, ["p1", "p2", "p3", "p1", "p2", "p3"])


# ------------------------------------------------------------ reproducibility

class TestReproducibility(unittest.TestCase):

    def play(self, seed):
        bots = make_table("montecarlo", ["calling_station", "maniac", "nit", "random_bot", "mirror"], 6, sims=30)
        sim = Simulator(bots, seed=seed)
        records = sim.run(150)
        return records, [(s.net_profit, s.hands_won, s.illegal_actions) for s in sim.stats.values()]

    def test_same_seed_same_results(self):
        self.assertEqual(self.play(7), self.play(7))

    def test_different_seed_different_results(self):
        self.assertNotEqual(self.play(7), self.play(8))

    def test_cards_dealt_do_not_depend_on_monte_carlo_samples(self):
        # The deck has its own random generator, so changing --sims changes the
        # bots' decisions but not the cards. (match_length=1 so everyone is dealt in.)
        def hole_cards_per_hand(sims):
            bots = make_table("montecarlo", ["mirror", "nit"], 3, sims=sims)
            sim = Simulator(bots, match_length=1, seed=21)
            dealt = []
            for _ in range(30):
                engine = sim.engine
                sim.play_hand()
                dealt.append([str(c) for p in engine.players.values() for c in p.hole_cards])
            return dealt

        self.assertEqual(hole_cards_per_hand(10), hole_cards_per_hand(60))


# ------------------------------------------------------------------ adapters

class TestAdapters(unittest.TestCase):

    def test_every_strategy_runs_without_crashing(self):
        names = list(STRATEGIES)                      # all 10 strategies at one table
        bots = make_table(names[0], names[1:], len(names), sims=30)
        sim = Simulator(bots, seed=4)
        sim.run(60)
        for stats in sim.stats.values():
            self.assertEqual(stats.errors, 0, f"{stats.player_id} crashed")

    def test_make_table_fills_seats_in_order(self):
        bots = make_table("montecarlo", ["nit", "maniac"], 5)
        self.assertEqual([b.player_id for b in bots],
                         ["P1-montecarlo", "P2-nit", "P3-maniac", "P4-nit", "P5-maniac"])

    def test_unknown_strategy_is_rejected(self):
        with self.assertRaises(ValueError):
            make_bot("X", "no_such_bot")

    def test_sample_counts(self):
        self.assertEqual(make_bot("A", "montecarlo").sims_for_phase("FLOP"), N_SIMS_BY_PHASE["FLOP"])
        self.assertEqual(make_bot("A", "montecarlo", sims=200).sims_for_phase("FLOP"), 200)

    def test_decide_sends_amounts_like_the_real_client(self):
        sim = Simulator([named("A", "maniac"), named("B", "calling_station")], seed=1)
        sim.engine.start_hand()
        action, amount = sim.bots["A"].decide(sim.state_for("A"))
        self.assertEqual((action, amount), ("raise", 1000))
        self.assertIs(type(amount), int)
        sim.engine.place_action("A", action, amount)
        self.assertEqual(sim.bots["B"].decide(sim.state_for("B")), ("call", 0))

    def test_parse_state_reads_the_simulator_state(self):
        sim = Simulator([named("A", "calling_station"), named("B", "calling_station")], seed=1)
        sim.engine.start_hand()
        st = parse_state(sim.state_for("A"), "A")
        self.assertEqual((st.phase, st.current_bet, st.minimum_raise, st.me_bet), ("PREFLOP", 20, 20, 10))
        self.assertEqual(len(st.hole), 2)
        self.assertEqual(st.opp_count, 1)


# ------------------------------------------------------------------ benchmark

def run_benchmark(argv):
    """Run benchmark.main() without printing its tables into the test output."""
    with contextlib.redirect_stdout(io.StringIO()):
        return benchmark.main(argv)


class TestBenchmark(unittest.TestCase):

    def test_benchmark_runs_and_writes_csv_files(self):
        with tempfile.TemporaryDirectory() as folder:
            summary = os.path.join(folder, "summary.csv")
            hands = os.path.join(folder, "hands.csv")
            results = run_benchmark(["--hands", "20", "--seed", "3", "--sims", "20", "--quiet",
                                     "--csv", summary, "--hand-csv", hands])
            self.assertEqual(results[0]["sim"].hands_played, 20)
            with open(summary, encoding="utf-8") as file:
                self.assertEqual(len(file.readlines()), 1 + 6)      # header + 6 players
            with open(hands, encoding="utf-8") as file:
                self.assertGreater(len(file.readlines()), 20)

    def test_vs_each_plays_one_table_per_opponent(self):
        results = run_benchmark(["--hands", "10", "--seed", "3", "--sims", "20", "--quiet",
                                 "--vs-each", "--opponents", "maniac,nit"])
        self.assertEqual([r["opponent"] for r in results], ["maniac", "nit"])

    def test_bad_options_stop_with_a_message(self):
        for argv in (["--sims", "abc"], ["--players", "1"], ["--opponents", "nobody"]):
            with self.subTest(argv=argv):
                with self.assertRaises(SystemExit):
                    run_benchmark(argv + ["--quiet"])


if __name__ == "__main__":
    unittest.main()
