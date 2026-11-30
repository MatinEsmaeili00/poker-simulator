"""
The ORIGINAL Monte Carlo bot (bot v1), frozen so the new bot can be compared with it.

This is bot/decision.py as it was at commit f36b59a, unchanged except for this
docstring. It decides from "equity against N random hands" and the pot odds.
Run it like any other opponent:

    python -m testing.benchmark --hands 1000 --seed 42 --opponents montecarlo_v1
    python -m testing.benchmark --hands 1000 --seed 42 --hero montecarlo_v1
"""

from bot.decision import legal_raise_target

def choose_action(st, equity):
    """
    Returns (action: str, amount: int).
    action in {"check","call","fold","raise"}.
    For raise, amount is the TOTAL street bet target.
    """
    to_call = max(st.current_bet - st.me_bet, 0)

    # No bet to face -> check or open-raise
    if to_call == 0:
        if st.can_raise and equity > 0.70:
            pot_after = st.pot + int(0.5 * st.pot)
            target = legal_raise_target(st, st.current_bet + pot_after // 2)
            if target > st.current_bet:
                return ("raise", target)
        return ("check", 0)

    # Facing a bet
    required = to_call / (st.pot + to_call)
    margin = equity - required

    if margin < -0.05:
        return ("fold", 0)

    if margin < 0.05:
        return ("call", 0)

    if st.can_raise and equity > 0.60:
        pot_after_call = st.pot + to_call
        target = legal_raise_target(
            st, st.current_bet + int(0.66 * pot_after_call)
        )
        if target > st.current_bet:
            return ("raise", target)

    return ("call", 0)


