"""
Offline poker simulator.

It plays hands on the OFFICIAL server engine: app/engine.py, downloaded unchanged
from https://github.com/binaya07/ai-poker-server by `python -m testing.get_engine`.
That engine already knows every rule: blinds, turn order, legal bets, all-ins,
side pots and showdown.

This file only does the job of server.py, minus the networking and waiting:

  * start a hand                       -> engine.start_hand()
  * whose turn is it?                  -> engine.current_turn
  * show that bot ITS OWN view         -> engine.snapshot(player_id)  (others' cards hidden)
  * apply the bot's action             -> engine.place_action(...)
  * action rejected?                   -> same as the server's 5 s timeout: check if allowed, else fold
  * contested showdown                 -> engine.finalize_showdown() right away (server waits 3 s)
  * match over?                        -> brand-new engine, like the "Restart match" button

It also keeps score for the benchmark (see PlayerStats).
"""

import json
import random
import time

try:
    from app.engine import Card, PokerEngine, Suit
except ModuleNotFoundError as error:
    # app/ is not stored in our git repo (the official server has no license file),
    # so each person downloads it once. Explain how, instead of a confusing error.
    if error.name not in ("app", "app.engine"):
        raise
    raise ModuleNotFoundError(
        "The official engine (app/engine.py) is missing. Download it once with:\n"
        "    python -m testing.get_engine"
    ) from error

# The server's default turn timeout in seconds (config.toml). The simulator never
# waits, but it counts decisions slower than this, because on the real server
# those turns would have been auto-checked or auto-folded.
TURN_TIMEOUT_SECONDS = 5.0

# How many example illegal actions / errors to keep for the report.
MAX_EXAMPLES_TO_KEEP = 10


class SeededEngine(PokerEngine):
    """
    The official PokerEngine with ONE change: where the shuffle randomness comes from.

    The official engine shuffles with Python's global `random` module. Our bots use
    that same global module for Monte Carlo sampling, so the cards dealt would
    depend on how many samples the bots happened to take. Giving the deck its own
    random generator means the same seed always deals the same cards, even if you
    change --sims or the opponents. That makes comparisons fair.

    Every poker rule is inherited unchanged from PokerEngine.
    """

    def __init__(self, deck_rng, starting_stack, small_blind, big_blind, max_hands):
        super().__init__(starting_stack=starting_stack, small_blind=small_blind,
                         big_blind=big_blind, max_hands=max_hands)
        self.deck_rng = deck_rng

    def _build_deck(self):
        # Same 52 cards in the same starting order as PokerEngine._build_deck(),
        # shuffled by our own generator instead of the global one.
        deck = [Card(rank, suit) for suit in Suit for rank in range(2, 15)]
        self.deck_rng.shuffle(deck)
        return deck


class PlayerStats:
    """Running totals for one player over the whole simulation."""

    def __init__(self, player_id, strategy_name):
        self.player_id = player_id
        self.strategy_name = strategy_name
        self.hands_played = 0          # hands this player was dealt into
        self.hands_won = 0             # hands where this player won all or part of a pot
        self.net_profit = 0            # chips won minus chips lost
        self.matches_won = 0           # finished matches where this player ended with the most chips
        self.busts = 0                 # times this player lost every chip
        self.illegal_actions = 0       # actions the engine rejected
        self.errors = 0                # times the bot's code crashed
        self.decisions = 0             # times the bot was asked to act
        self.total_decision_time = 0.0 # seconds
        self.max_decision_time = 0.0   # seconds
        self.slow_decisions = 0        # decisions slower than TURN_TIMEOUT_SECONDS

    def win_rate(self):
        """Fraction of the hands played that this player won (0.0 to 1.0)."""
        if self.hands_played == 0:
            return 0.0
        return self.hands_won / self.hands_played

    def profit_per_hand(self):
        if self.hands_played == 0:
            return 0.0
        return self.net_profit / self.hands_played

    def bb_per_100(self, big_blind):
        """Big blinds won per 100 hands, the standard poker win-rate unit."""
        if self.hands_played == 0:
            return 0.0
        return (self.net_profit / big_blind) / self.hands_played * 100

    def avg_decision_ms(self):
        if self.decisions == 0:
            return 0.0
        return self.total_decision_time / self.decisions * 1000


class Simulator:
    """
    Plays hands between a list of BotPlayer objects (see testing/adapters.py).

    Bankrupt players and resets work like the official server:
      * Everyone starts a match with starting_stack chips.
      * Chips carry over from hand to hand inside a match.
      * A player with 0 chips is not dealt in and sits out the rest of the match.
      * A match ends after match_length hands, or when only one player has chips.
      * Then a new match starts and EVERYONE gets starting_stack chips again.
    """

    def __init__(self, bots, starting_stack=1000, small_blind=10, big_blind=20,
                 match_length=100, seed=None):
        player_ids = [bot.player_id for bot in bots]
        if len(bots) < 2:
            raise ValueError("Need at least 2 bots")
        if len(set(player_ids)) != len(player_ids):
            raise ValueError("Every bot needs a different player_id")

        self.bots = {}                  # player_id -> BotPlayer
        for bot in bots:
            self.bots[bot.player_id] = bot

        self.starting_stack = starting_stack
        self.small_blind = small_blind
        self.big_blind = big_blind
        self.match_length = match_length

        # Two sources of randomness, both seeded, so a seed repeats a run exactly:
        #   deck_rng      -> shuffles the cards (used by SeededEngine)
        #   global random -> used by the bots (Monte Carlo sampling, random_bot)
        self.deck_rng = random.Random(seed)
        if seed is not None:
            random.seed(seed)

        self.stats = {}                 # player_id -> PlayerStats
        for bot in bots:
            self.stats[bot.player_id] = PlayerStats(bot.player_id, bot.strategy_name)

        self.seat_order = list(player_ids)
        self.hands_played = 0
        self.matches_finished = 0
        self.match_number = 0
        self.engine = None
        self.problem_counts = {}        # (player_id, message) -> how many times
        self.problem_examples = []      # a few full examples for the report
        self.start_new_match()

    # ------------------------------------------------------------------ matches

    def start_new_match(self):
        """
        Like pressing "Restart match" on the server: a brand-new engine, and every
        player starts again with starting_stack chips.

        The official engine always gives the dealer button to the first player who
        joined. So for each new match we move the first seat to the end of the
        list. Everyone keeps the same neighbours, but the first button moves around
        the table, so no seat gets an unfair head start in position.
        """
        if self.match_number > 0:
            self.seat_order = self.seat_order[1:] + self.seat_order[:1]
        self.match_number += 1
        self.engine = SeededEngine(self.deck_rng, self.starting_stack, self.small_blind,
                                   self.big_blind, self.match_length)
        for player_id in self.seat_order:
            self.engine.add_player(player_id, player_id)

    def finish_match(self):
        """Give a match win to whoever has the most chips (ties count for everyone tied)."""
        best = max(player.stack for player in self.engine.players.values())
        for player_id, player in self.engine.players.items():
            if player.stack == best:
                self.stats[player_id].matches_won += 1
        self.matches_finished += 1

    # -------------------------------------------------------------------- hands

    def play_hand(self):
        """Play one complete hand. Returns a dictionary describing what happened."""
        engine = self.engine
        stacks_before = {}
        for player_id, player in engine.players.items():
            stacks_before[player_id] = player.stack
        chips_before = sum(stacks_before.values())

        engine.start_hand()   # shuffles, deals, posts blinds, sets current_turn

        # Players with 0 chips get no cards (the engine marks them as folded).
        dealt_in = [pid for pid, player in engine.players.items() if player.hole_cards]

        # Betting: keep asking whoever's turn it is until the hand is over.
        # The engine moves through flop/turn/river by itself, and deals out the
        # rest of the board when everyone is all-in.
        while engine.phase not in ("WAITING", "SHOWDOWN"):
            self.play_turn()

        # A contested pot stops at SHOWDOWN (so the browser can show the cards).
        # The server pays it out 3 seconds later; we pay it out right away.
        went_to_showdown = engine.phase == "SHOWDOWN"
        if went_to_showdown:
            engine.finalize_showdown()

        payout = engine.last_action   # {"type": "payout", "winners": [...], "pot": ...}
        winners = payout["winners"]

        # Safety check: chips must never be created or destroyed.
        chips_after = sum(player.stack for player in engine.players.values())
        if chips_after != chips_before or engine.pot != 0:
            raise RuntimeError(f"Chip conservation broken in hand {self.hands_played + 1}: "
                               f"{chips_before} chips before, {chips_after} after")

        # Update everyone's stats.
        profits = {}
        for player_id in dealt_in:
            player = engine.players[player_id]
            profit = player.stack - stacks_before[player_id]
            profits[player_id] = profit
            stats = self.stats[player_id]
            stats.hands_played += 1
            stats.net_profit += profit
            if player_id in winners:
                stats.hands_won += 1
            if player.stack == 0:
                stats.busts += 1

        self.hands_played += 1
        record = {
            "hand": self.hands_played,
            "match": self.match_number,
            "hand_in_match": engine.hand_number,
            "pot": payout["pot"],
            "winners": list(winners),
            "showdown": went_to_showdown,
            "board": " ".join(str(card) for card in engine.community_cards),
            "profits": profits,
        }

        # Match over? (hand limit reached, or only one player has chips left)
        if engine.match_complete:
            self.finish_match()
            self.start_new_match()

        return record

    def run(self, num_hands):
        """Play num_hands hands and return the list of hand records."""
        records = []
        for _ in range(num_hands):
            records.append(self.play_hand())
        return records

    # -------------------------------------------------------------------- turns

    def play_turn(self):
        """Ask the player whose turn it is for an action, and apply it."""
        engine = self.engine
        player_id = engine.current_turn
        if player_id is None:
            raise RuntimeError("The hand is still running but the engine says nobody is to act")
        bot = self.bots[player_id]
        stats = self.stats[player_id]

        # 1. Ask the bot, using only what the server would show this player.
        state = self.state_for(player_id)
        start = time.perf_counter()
        crashed = False
        try:
            action, amount = bot.decide(state)
        except Exception as error:    # the bot's code crashed
            crashed = True
            stats.errors += 1
            self.remember_problem(player_id, "error", repr(error))
        seconds = time.perf_counter() - start

        stats.decisions += 1
        stats.total_decision_time += seconds
        if seconds > stats.max_decision_time:
            stats.max_decision_time = seconds
        if seconds > TURN_TIMEOUT_SECONDS:
            stats.slow_decisions += 1

        # 2. Give the action to the engine. The engine checks every rule.
        if not crashed:
            result = engine.place_action(player_id, action, amount)
            if result["ok"]:
                return
            stats.illegal_actions += 1
            self.remember_problem(player_id, f"illegal action: {action} {amount}", result["error"])

        # 3. The bot crashed or sent an illegal action. On the real server it would
        #    never get a valid action in, and after 5 seconds the server "checks if
        #    allowed, otherwise folds" (server.py, _expire_turn). We do that now.
        player = engine.players[player_id]
        if player.bet == engine.current_bet:
            fallback = "check"
        else:
            fallback = "fold"
        result = engine.place_action(player_id, fallback)
        if not result["ok"]:
            raise RuntimeError(f"The timeout fallback '{fallback}' was rejected: {result['error']}")

    def state_for(self, player_id):
        """
        The state message the server would send to this player.

        engine.snapshot(player_id) shows this player's own hole cards and hides
        everyone else's as {"rank": "?", "suit": "?", "label": "??"}. Cards are only
        revealed at SHOWDOWN, and bots are never asked to act at showdown.
        """
        payload = self.engine.snapshot(player_id)
        # server.py adds these table-control fields to every state message.
        payload["can_start"] = self.engine.can_start_hand()
        payload["running"] = True
        payload["paused"] = False
        payload["speed"] = {"action_delay": 0.0, "showdown_reveal": 0.0}
        # Turn it into JSON text and back, exactly like sending it over the network.
        # The bot gets its own copy, so it can't change the engine's data by accident.
        return json.loads(json.dumps(payload))

    def remember_problem(self, player_id, what, message):
        """Count an illegal action or error, and keep a few examples."""
        key = (player_id, message)
        self.problem_counts[key] = self.problem_counts.get(key, 0) + 1
        if len(self.problem_examples) < MAX_EXAMPLES_TO_KEEP:
            self.problem_examples.append({
                "hand": self.hands_played + 1,
                "phase": self.engine.phase,
                "player": player_id,
                "what": what,
                "message": message,
            })
