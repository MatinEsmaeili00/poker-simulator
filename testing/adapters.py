"""
Adapters: connect the existing bots to the simulator.

Every bot in this project has the same "brain" function:

    choose_action(st, equity)  ->  (action, amount)

On the real server, bot/client.py wraps that function like this, every turn:

    1. receive the state JSON from the server
    2. st = parse_state(payload, player_id)                   (bot/state.py)
    3. equity = monte_carlo_equity(st.hole, st.community,     (bot/equity.py)
                                   max(st.opp_count, 1), n_sims)
    4. action, amount = choose_action(st, equity)             (bot/decision.py)
    5. send {"type": "action", "action": action}
       plus "amount": int(amount) only when the action is "raise"

BotPlayer.decide() below does exactly the same steps, just without the network.
That way we test the real bot code, not a copy of it.
"""

from bot.decision import N_SIMS_BY_PHASE
from bot.decision import choose_action as montecarlo_choose_action
from bot.decision import new_bot as new_montecarlo_bot
from bot.equity import monte_carlo_equity
from bot.state import parse_state

from testing.strategies import calling_station
from testing.strategies import fold_bot
from testing.strategies import maniac
from testing.strategies import mirror
from testing.strategies import mirror_loose
from testing.strategies import mirror_tight
from testing.strategies import montecarlo_v1
from testing.strategies import nit
from testing.strategies import random_bot
from testing.strategies import stab_bot


# Every strategy we can put at the table.
#   name -> (choose_action function, does it use the equity number?)
#
# "uses equity" matters for speed. Monte Carlo equity is by far the slowest
# step, so we only compute it for bots that actually read it. Bots marked False
# receive equity=None. (If someone later changes one of those bots to use
# equity, it will crash, the crash is counted as an "error" in the benchmark,
# and you should flip its flag here to True.)
STRATEGIES = {
    "montecarlo":      (montecarlo_choose_action, False),  # our main bot, v2 (bot/decision.py);
                                                           # computes its own range-based equity
    "montecarlo_v1":   (montecarlo_v1.choose_action, True),  # the original bot, frozen for comparison
    "calling_station": (calling_station.choose_action, False),
    "fold_bot":        (fold_bot.choose_action, False),
    "maniac":          (maniac.choose_action, False),
    "mirror":          (mirror.make_strategy(), True),     # mirror with its default settings
    "mirror_loose":    (mirror_loose.choose_action, True),
    "mirror_tight":    (mirror_tight.choose_action, True),
    "nit":             (nit.choose_action, True),          # uses equity after the flop
    "random_bot":      (random_bot.choose_action, False),
    "stab_bot":        (stab_bot.choose_action, False),
}


# Strategies that remember opponents between hands. Every seat gets its own fresh
# copy from these factories, so two seats, two tables or two test runs never
# share memory (that would make results depend on what ran before).
FACTORIES = {
    "montecarlo": new_montecarlo_bot,
}


class BotPlayer:
    """One seat at the table, played by one strategy."""

    def __init__(self, player_id, strategy_name, choose_action, uses_equity, sims=None):
        self.player_id = player_id          # e.g. "P1-montecarlo"
        self.strategy_name = strategy_name  # e.g. "montecarlo"
        self.choose_action = choose_action  # the bot's brain function
        self.uses_equity = uses_equity      # True -> compute Monte Carlo equity first
        # sims = number of Monte Carlo samples per decision.
        #   None -> use the bot's real numbers from bot/decision.py (N_SIMS_BY_PHASE)
        #   200  -> use 200 samples on every street (much faster, a bit less accurate)
        self.sims = sims

    def sims_for_phase(self, phase):
        """How many Monte Carlo samples to use on this street."""
        if self.sims is None:
            return N_SIMS_BY_PHASE.get(phase, 2000)   # same default as bot/client.py
        return self.sims

    def decide(self, payload):
        """
        payload = the state dictionary the server would send to this player
        (opponents' cards are already hidden as "??").

        Returns (action, amount) exactly the way bot/client.py would send it.
        """
        # Step 2: turn the raw dictionary into a ParsedState (the bot's own parser).
        st = parse_state(payload, self.player_id)

        # Step 3: Monte Carlo equity (only if this bot uses it).
        equity = None
        if self.uses_equity:
            n_sims = self.sims_for_phase(st.phase)
            equity = monte_carlo_equity(st.hole, st.community, max(st.opp_count, 1), n_sims=n_sims)

        # Step 4: ask the bot's brain.
        action, amount = self.choose_action(st, equity)

        # Step 5: client.py only sends an amount for "raise", converted to int.
        if action == "raise":
            return action, int(amount)
        return action, 0


def make_bot(player_id, strategy_name, sims=None):
    """Create a BotPlayer from a strategy name in STRATEGIES."""
    if strategy_name not in STRATEGIES:
        known = ", ".join(sorted(STRATEGIES))
        raise ValueError(f"Unknown strategy '{strategy_name}'. Known strategies: {known}")
    choose_action, uses_equity = STRATEGIES[strategy_name]
    if strategy_name in FACTORIES:
        choose_action = FACTORIES[strategy_name](player_id)
    return BotPlayer(player_id, strategy_name, choose_action, uses_equity, sims)


def make_table(hero, opponents, num_players, sims=None):
    """
    Build the list of seats for one table.

    hero        -> strategy name for seat 1 (normally "montecarlo")
    opponents   -> list of strategy names; they fill seats 2, 3, ... in order,
                   starting over from the beginning of the list if it runs out
    num_players -> total number of seats

    Example: make_table("montecarlo", ["nit", "maniac"], 5) gives
        P1-montecarlo, P2-nit, P3-maniac, P4-nit, P5-maniac
    """
    if num_players < 2:
        raise ValueError("Need at least 2 players")
    if not opponents:
        raise ValueError("Need at least one opponent strategy")

    bots = [make_bot("P1-" + hero, hero, sims)]
    for seat in range(2, num_players + 1):
        name = opponents[(seat - 2) % len(opponents)]
        bots.append(make_bot(f"P{seat}-{name}", name, sims))
    return bots
