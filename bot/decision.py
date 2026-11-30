"""
Turn a ParsedState into a legal (action, amount) pair.

Bot v2. The first version (kept as testing/strategies/montecarlo_v1.py) compared
"equity against N random hands" with the pot odds. Version 2 keeps the same
building blocks (Monte Carlo equity, pot odds) but fixes what made it lose:

  1. Opponents don't hold random cards. Each opponent gets a RANGE built from
     what it did this hand and how it has played so far (bot/opponents.py,
     bot/ranges.py). A raise from a tight player now means a strong hand.
  2. Every choice is an expected-value (EV) comparison in chips:
         fold      = 0
         check     = equity x pot
         call      = equity x (pot + call) - call
         bet/raise = P(all fold) x pot + P(called) x (equity-when-called x final pot - our chips in)
     This one formula produces value bets, bluffs, steals and folds, and it
     adapts when opponents fold more or less often.
  3. Position, stack sizes and raise sizes matter (open-raises, 3-bets, all-ins).
  4. Raises are always legal: the "short all-in doesn't reopen raising" rule
     the old bot broke is now tracked.

The returned amount for "raise" is the TOTAL street bet target (server rule).
"""

import random
import time

from .equity import range_equity
from .opponents import OpponentModel
from .preflop import COMBO_PERCENTILE, percentile
from .ranges import Range, board_strength, live_combos, narrow, preflop_weights

# Kept for backward compatibility: the old bot, the simulator's --sims production
# option and the tests use these numbers. Bot v2 uses SIMS below.
N_SIMS_BY_PHASE = {
    "PREFLOP": 3000,
    "FLOP":    3000,
    "TURN":    2000,
    "RIVER":   2000,
}

# Monte Carlo samples per equity estimate. A decision makes one or two
# estimates. Against ranges, a few hundred samples give about +/-2.5% accuracy,
# which is plenty next to the uncertainty about the ranges themselves.
SIMS = {"PREFLOP": 300, "FLOP": 400, "TURN": 400, "RIVER": 400}

# Stop sampling after this long. The server's turn timer is 5 s; typical
# decisions take 20 to 80 ms.
DECISION_BUDGET_S = 1.5

BOARD_SIZE = {"FLOP": 3, "TURN": 4, "RIVER": 5}


def legal_raise_target(st, desired_total):
    """Clamp a desired total street bet to a legal raise target."""
    lo = st.current_bet + st.minimum_raise
    hi = st.me_bet + st.me_stack
    if hi < lo:                       # only legal "raise" is a short all-in
        return hi
    return max(lo, min(desired_total, hi))


def fallback_action(st):
    """Used if the decision code fails: check if free, otherwise fold."""
    if st.me_bet == st.current_bet:
        return ("check", 0)
    return ("fold", 0)


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


class Context:
    """Facts about the current decision, computed once."""

    def __init__(self, st):
        self.st = st
        raw = st.raw or {}
        self.raw = raw
        self.bb = st.big_blind or raw.get("big_blind") or 20
        self.hole = list(st.hole)
        self.board = list(st.community)
        self.dead = self.hole + self.board
        self.to_call = max(st.current_bet - st.me_bet, 0)
        self.pot = st.pot
        self.my_total = st.me_bet + st.me_stack
        self.opps = [p for p in st.players_raw
                     if p["id"] != st.player_id and not p["folded"] and p.get("hole_cards")]
        self.opp_ids = [p["id"] for p in self.opps]
        biggest = max((p["stack"] + p["bet"] for p in self.opps), default=0)
        self.eff_total = min(self.my_total, biggest)      # most chips that can change hands with one player
        self.combos = live_combos(self.dead)
        self.pf_strength = [COMBO_PERCENTILE[c] for c in self.combos]

        seats = [p["id"] for p in st.players_raw]
        anchor = st.big_blind_player if st.phase == "PREFLOP" else st.dealer
        if anchor in seats:
            i = seats.index(anchor)
            self.order = seats[i + 1:] + seats[:i + 1]
        else:
            self.order = seats
        post_anchor = st.dealer if st.dealer in seats else seats[-1]
        j = seats.index(post_anchor)
        post_order = seats[j + 1:] + seats[:j + 1]
        me_pos = post_order.index(st.player_id)
        # In position = nobody who can still act sits after us on later streets.
        self.in_position = not any(post_order.index(p["id"]) > me_pos for p in self.opps if not p["all_in"])


class PokerBot:
    """One bot seat. Keeps its own opponent statistics between hands."""

    def __init__(self, player_id=None, sims_scale=1.0):
        self.player_id = player_id
        self.model = OpponentModel(player_id)
        self.sims_scale = sims_scale
        self.acted_at = {}          # (hand key, phase) -> current bet right after our last action
        self.last_info = {}         # numbers behind the last decision, for logging
        self.deadline = None

    # ---------------------------------------------------------------- public

    def observe(self, raw):
        """Learn from a state message that isn't necessarily our turn (live client)."""
        if self.player_id is not None:
            self.model.observe(raw, self.player_id)

    def choose_action(self, st, equity=None):
        """Same signature as the old bot. `equity` is ignored: v2 computes its own."""
        if self.player_id is None:
            self.player_id = st.player_id
        if st.raw:
            self.model.observe(st.raw, st.player_id)
        self.deadline = time.perf_counter() + DECISION_BUDGET_S
        self.last_info = {}
        try:
            action, amount = self._decide(st)
        except Exception as error:            # never crash at the table
            self.last_info["error"] = repr(error)
            action, amount = fallback_action(st)
        action, amount = self._make_legal(st, action, amount)
        self._remember(st, action, amount)
        return action, amount

    # ------------------------------------------------------------- legality

    def _hand_key(self, st):
        return (st.hand_number, tuple(sorted(st.hole or [])))

    def _may_raise(self, st):
        """Can we legally raise right now? Adds the short all-in rule to st.can_raise."""
        if not st.can_raise or st.me_stack <= 0:
            return False
        if st.me_bet + st.me_stack <= st.current_bet:
            return False                      # all we can do is call (maybe all-in)
        faced = self.acted_at.get((self._hand_key(st), st.phase))
        if faced is not None and faced > 0 and st.current_bet - faced < st.minimum_raise:
            return False                      # a short all-in did not reopen raising for us
        return True

    def _make_legal(self, st, action, amount):
        to_call = max(st.current_bet - st.me_bet, 0)
        if action == "raise":
            if not self._may_raise(st):
                action = "call" if to_call > 0 else "check"
            else:
                hi = st.me_bet + st.me_stack
                target = legal_raise_target(st, int(amount))
                if hi - target < 0.15 * hi:   # leaving a tiny stack behind makes no sense
                    target = hi
                if target <= st.current_bet:
                    action = "call" if to_call > 0 else "check"
                else:
                    return ("raise", int(target))
        if action == "call" and to_call == 0:
            return ("check", 0)
        if action == "check" and to_call > 0:
            return ("fold", 0)
        if action == "fold" and to_call == 0:
            return ("check", 0)
        if action not in ("check", "call", "fold"):
            return fallback_action(st)
        return (action, 0)

    def _remember(self, st, action, amount):
        key = (self._hand_key(st), st.phase)
        if len(self.acted_at) > 64:
            self.acted_at.clear()
        self.acted_at[key] = amount if action == "raise" else st.current_bet
        self.model.hero_acted(st, action, amount)

    # ---------------------------------------------------------------- ranges

    def _preflop_width(self, pid):
        """Share of starting hands this opponent shows up with, given its preflop action."""
        stats = self.model.stats_for(pid)
        role, level = self.model.preflop_role(pid)
        if role == "raiser":
            if level == 0:
                return max(0.03, stats.rate("pfr"))
            return max(0.02, stats.rate("pf_3bet") * (0.7 ** (level - 1)))
        if role == "caller":
            width = stats.rate("pf_cont") * (0.6 if level >= 2 else 1.0)
            return max(0.05, min(width, max(stats.rate("vpip"), 0.05)))
        if role == "limper":
            return max(0.10, stats.rate("vpip"))
        return 1.0                            # blind that checked, or hasn't acted yet

    def _range(self, ctx, pid, keep=None, p_in=1.0, pre_width=None):
        """
        Weighted range for one opponent. `keep` narrows it further to its
        strongest share (used for "the hands that would continue vs our bet").
        """
        stats = self.model.stats_for(pid)
        width = self._preflop_width(pid) if pre_width is None else pre_width
        weights = preflop_weights(ctx.combos, width)
        for phase in ("FLOP", "TURN", "RIVER"):
            size = BOARD_SIZE[phase]
            if len(ctx.board) < size:
                break
            role = self.model.street_role(pid, phase)
            if role is None:
                continue
            strength = board_strength(ctx.combos, ctx.board[:size], ctx.dead)
            if role == "agg":
                weights = narrow(weights, strength, max(0.12, stats.rate("agg")))
            else:
                weights = narrow(weights, strength, max(0.25, 1.0 - stats.rate("fold")))
        if keep is not None and keep < 0.999:
            strength = ctx.pf_strength if not ctx.board else board_strength(ctx.combos, ctx.board, ctx.dead)
            weights = narrow(weights, strength, keep)
        return Range(ctx.combos, weights, p_in)

    def _equity(self, ctx, ranges, need_opponent=False):
        n = max(60, int(SIMS.get(ctx.st.phase, 400) * self.sims_scale))
        return range_equity(ctx.hole, ctx.board, ranges, n, random,
                            need_opponent=need_opponent, deadline=self.deadline)

    # -------------------------------------------------------------- decisions

    def _decide(self, st):
        ctx = Context(st)
        if not ctx.opps:
            return ("check", 0) if ctx.to_call == 0 else ("call", 0)
        if st.phase == "PREFLOP":
            return self._preflop(ctx)
        return self._postflop(ctx)

    def _best(self, options):
        """options: list of (ev, action, amount). Highest EV wins; ties go to the cheaper action."""
        best = max(options, key=lambda o: o[0])
        self.last_info["options"] = [(round(ev, 1), a, amt) for ev, a, amt in options]
        return best[1], best[2]

    def _raise_ev(self, pot, added, caller_adds, p_all_fold, eq_called, realize):
        return p_all_fold * pot + (1 - p_all_fold) * (realize * eq_called * (pot + added + caller_adds) - added)

    # .................................................................. preflop

    def _preflop(self, ctx):
        st = ctx.st
        bb = ctx.bb
        model = self.model
        raised = st.current_bet > bb
        may_raise = self._may_raise(st)
        my_pct = percentile(ctx.hole)

        now_ranges = []       # opponents as things stand (for check / call)
        cont_ranges = []      # opponents that continue against our raise
        fold_probs = []
        limpers = 0
        callers = 0
        for p in ctx.opps:
            pid = p["id"]
            stats = model.stats_for(pid)
            role, _ = model.preflop_role(pid)
            if role == "limper":
                limpers += 1
            if role == "caller":
                callers += 1
            width = self._preflop_width(pid)
            pending = not p["all_in"] and p["bet"] < st.current_bet
            if role == "unacted" or (pending and role in ("blind", "limper")):
                # Still to act on the current bet: may fold, call or raise.
                stay = 1.0 if (pid == st.big_blind_player and not raised) else stats.rate("pf_cont" if raised else "vpip")
                now_ranges.append(self._range(ctx, pid, pre_width=min(width, stay) if stay < 1 else width,
                                              p_in=stay))
            else:
                now_ranges.append(self._range(ctx, pid))

            # Facing our raise:
            if p["all_in"]:
                cont = 1.0
            elif role == "raiser":
                cont = clamp(stats.rate("pf_cont") / max(self._preflop_width(pid), 0.01), 0.3, 1.0)
            elif role == "caller":
                cont = stats.rate("pf_cont") * 0.7
            else:
                cont = stats.rate("pf_cont") * (0.8 if raised else 1.0)
            cont = clamp(cont, 0.02, 1.0)
            fold_probs.append(1.0 - cont)
            cont_ranges.append(self._range(ctx, pid, pre_width=max(0.02, width * cont), p_in=cont))

        eq_now = self._equity(ctx, now_ranges)
        self.last_info.update(eq=eq_now, pct=round(my_pct, 3))
        pot = ctx.pot
        to_call = ctx.to_call
        call_all_in = to_call >= st.me_stack
        realize = 1.0 if call_all_in else (0.9 if ctx.in_position else 0.8)
        if not raised:
            realize -= 0.05                    # limped pots get raised behind us

        options = []
        if to_call == 0:
            options.append((realize * eq_now * pot, "check", 0))
        else:
            options.append((0.0, "fold", 0))
            options.append((realize * eq_now * (pot + to_call) - to_call, "call", 0))

        if may_raise:
            targets = []
            if not raised:
                if st.player_id == st.big_blind_player:
                    open_to = bb * (3.5 + limpers)
                elif st.player_id == st.small_blind_player:
                    open_to = bb * (3 + limpers)
                else:
                    open_to = bb * (2.5 + limpers)
            else:
                open_to = st.current_bet * (3.0 if ctx.in_position else 3.5) + st.current_bet * callers
            open_to = int(open_to)
            if open_to < 0.4 * ctx.my_total:
                targets.append(open_to)
            if ctx.eff_total <= 30 * bb or open_to >= 0.4 * ctx.my_total:
                targets.append(ctx.my_total)
            if targets:
                p_fold = 1.0
                for f in fold_probs:
                    p_fold *= f
                eq_called = self._equity(ctx, cont_ranges, need_opponent=True)
                self.last_info.update(eq_called=eq_called, p_fold=round(p_fold, 3))
                biggest_other_bet = max((p["bet"] for p in ctx.opps), default=0)
                for target in targets:
                    target = legal_raise_target(st, target)
                    if target <= st.current_bet:
                        continue
                    added = target - st.me_bet
                    caller_adds = max(0, min(target, ctx.eff_total) - biggest_other_bet)
                    all_in = target >= ctx.my_total or target >= ctx.eff_total
                    ev = self._raise_ev(pot, added, caller_adds, p_fold, eq_called, 1.0 if all_in else 0.92)
                    options.append((ev, "raise", target))
        return self._best(options)

    # ................................................................ postflop

    def _postflop(self, ctx):
        st = ctx.st
        model = self.model
        pot = ctx.pot
        to_call = ctx.to_call
        river = st.phase == "RIVER"
        may_raise = self._may_raise(st)

        now_ranges = [self._range(ctx, pid) for pid in ctx.opp_ids]
        eq_now = self._equity(ctx, now_ranges)
        self.last_info["eq"] = eq_now

        options = []
        if to_call == 0:
            realize = 1.0 if river else (0.95 if ctx.in_position else 0.85)
            options.append((realize * eq_now * pot, "check", 0))
            if may_raise and pot > 0:
                sizes = [0.5, 0.75, 1.0]
                bets = sorted({max(st.minimum_raise, int(pot * s)) for s in sizes})
                if st.me_stack <= 1.5 * pot:
                    bets.append(ctx.my_total)
                folds_base = []
                cont_ranges = []
                for p in ctx.opps:
                    stats = model.stats_for(p["id"])
                    fold = 0.0 if p["all_in"] else stats.rate("fold")
                    folds_base.append(fold)
                    cont_ranges.append(self._range(ctx, p["id"], keep=max(0.05, 1.0 - fold)))
                eq_called = self._equity(ctx, cont_ranges)
                self.last_info["eq_called"] = eq_called
                for bet in bets:
                    target = legal_raise_target(st, bet)
                    if target <= st.current_bet:
                        continue
                    added = target - st.me_bet
                    size = added / pot
                    p_fold, callers = 1.0, 0.0
                    for fold in folds_base:
                        f = clamp(fold * (0.85 + 0.25 * size), 0.0, 0.95)
                        p_fold *= f
                        callers += 1.0 - f
                    expected_callers = max(1.0, callers / max(1e-9, 1.0 - p_fold))
                    all_in = target >= ctx.my_total
                    real = 1.0 if (river or all_in) else (0.95 if ctx.in_position else 0.9)
                    ev = self._raise_ev(pot, added, added * expected_callers, p_fold, eq_called, real)
                    options.append((ev, "raise", target))
        else:
            call_all_in = to_call >= st.me_stack
            realize = 1.0 if (river or call_all_in) else (0.95 if ctx.in_position else 0.85)
            options.append((0.0, "fold", 0))
            options.append((realize * eq_now * (pot + to_call) - to_call, "call", 0))
            if may_raise:
                target = st.current_bet * 3
                if target >= 0.45 * ctx.my_total or st.me_stack <= pot + to_call:
                    target = ctx.my_total
                target = legal_raise_target(st, target)
                if target > st.current_bet:
                    p_fold = 1.0
                    cont_ranges = []
                    for p in ctx.opps:
                        stats = model.stats_for(p["id"])
                        fold = stats.rate("fold")
                        if p["all_in"]:
                            fold = 0.0
                        elif p["bet"] >= st.current_bet:
                            fold *= 0.6               # the bettor already showed strength
                        fold = clamp(fold, 0.0, 0.95)
                        p_fold *= fold
                        cont_ranges.append(self._range(ctx, p["id"], keep=max(0.05, 1.0 - fold)))
                    eq_called = self._equity(ctx, cont_ranges)
                    self.last_info["eq_called"] = eq_called
                    added = target - st.me_bet
                    caller_adds = max(0, min(target, ctx.eff_total) - st.current_bet)
                    all_in = target >= ctx.my_total
                    real = 1.0 if (river or all_in) else 0.95
                    ev = self._raise_ev(pot, added, caller_adds, p_fold, eq_called, real)
                    options.append((ev, "raise", target))
        return self._best(options)


# ------------------------------------------------------------ module-level API

_bots = {}


def new_bot(player_id=None):
    """A fresh bot with empty opponent statistics. Returns its choose_action function."""
    return PokerBot(player_id).choose_action


def get_bot(player_id):
    """The shared bot instance for one player id (used by bot/client.py)."""
    if player_id not in _bots:
        _bots[player_id] = PokerBot(player_id)
    return _bots[player_id]


def choose_action(st, equity=None):
    """
    Returns (action: str, amount: int), action in {"check","call","fold","raise"}.
    For raise, amount is the TOTAL street bet target.
    Kept as a plain function so existing callers keep working; it remembers
    opponents per player id.
    """
    return get_bot(st.player_id).choose_action(st, equity)
