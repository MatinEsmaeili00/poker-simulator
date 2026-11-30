"""
Opponent model: learn how each opponent plays, from the state messages alone.

Why this exists
---------------
The first bot computed its chance of winning as if every opponent held two
random cards. That is fine against a bot that plays every hand, but badly wrong
against a tight bot that only bets with strong hands. To fix that we need to
know, for each opponent, how often it does things:

    vpip     how often it puts money in before the flop (any call or raise)
    pfr      how often it raises before the flop
    pf_cont  when someone ELSE raised before the flop, how often it continues
    pf_3bet  when someone else raised before the flop, how often it raises again
    agg      on a flop/turn/river it sees, how often it bets or raises
    fold     on a flop/turn/river where it faces a bet, how often it folds

Each number starts at a sensible "prior" guess and moves toward what we
actually observe (see OpponentStats.rate). After 20 to 30 hands the observed
behaviour dominates.

What we can see
---------------
The server sends a "state" message (engine.snapshot) that shows every player's
bet on the current street, whether they folded, stacks, the dealer and blinds,
and the most recent action. In the offline simulator the bot only receives the
message when it is its own turn; on the live server bot/client.py also passes
every broadcast. The code below works with either: it compares successive
messages of the same hand and infers what happened in between.

Everything is keyed by player id, and nothing here reads player names, so the
model can't "cheat" by recognising a strategy from its name.
"""

STREETS = ("PREFLOP", "FLOP", "TURN", "RIVER")

# name -> (prior rate, prior weight in "pretend observations")
PRIORS = {
    "vpip": (0.35, 8),
    "pfr": (0.15, 8),
    "pf_cont": (0.40, 8),
    "pf_3bet": (0.08, 8),
    "agg": (0.30, 8),
    "fold": (0.45, 8),
}


class OpponentStats:
    """Counters for one opponent."""

    def __init__(self):
        self.counts = {name: [0, 0] for name in PRIORS}   # name -> [times it happened, chances]

    def add(self, name, happened):
        counter = self.counts[name]
        counter[0] += 1 if happened else 0
        counter[1] += 1

    def rate(self, name):
        """Observed rate, pulled toward the prior when we have few observations."""
        hits, chances = self.counts[name]
        prior, weight = PRIORS[name]
        return (hits + prior * weight) / (chances + weight)

    def chances(self, name):
        return self.counts[name][1]


class StreetLog:
    """What we saw happen on one street of one hand."""

    def __init__(self, phase, live_start, board):
        self.phase = phase
        self.board = list(board)
        self.live_start = list(live_start)   # opponents able to act when the street began
        self.max_bet = 0                     # highest current_bet seen on this street
        self.bets = {}                       # player id -> highest bet seen
        self.raisers = []                    # player ids seen betting or raising, in order
        self.folded = []                     # opponents seen folding on this street
        self.faced_bet = []                  # opponents that faced someone else's bet
        self.closed = False                  # True once we saw the street finish
        self.live_end = None                 # opponents still in when it finished
        self.fold_result = {}                # opponent id -> folded? (decided at hand end)
        self.hero_acted_pos = None           # our position in the action order when we acted


class HandLog:
    """Everything the model remembers about the current hand."""

    def __init__(self, key, raw, me):
        self.key = key
        self.hand_number = raw["hand_number"]
        self.me = me
        self.seats = [p["id"] for p in raw["players"]]
        self.dealer = raw.get("dealer")
        self.sb_player = raw.get("small_blind_player")
        self.bb_player = raw.get("big_blind_player")
        self.small_blind = raw.get("small_blind", 0)
        self.big_blind = raw.get("big_blind", 0)
        # Players dealt into this hand (players with 0 chips get no cards).
        self.dealt = [p["id"] for p in raw["players"] if p.get("hole_cards")]
        me_row = next(p for p in raw["players"] if p["id"] == me)
        self.start_total = me_row["stack"] + me_row["bet"] if raw["phase"] == "PREFLOP" else None
        self.streets = {}                    # phase -> StreetLog
        self.order = {}                      # phase -> action order (player ids)
        self.ended = False
        self.preflop_recorded = False
        self.last_live = None                # opponents still in at the last message we processed
        # Our own last aggressive action, to work out afterwards whether everyone folded.
        self.hero_last = None                # dict(phase, aggressive, stack_after, pot_after, live)

    def action_order(self, phase):
        """Player ids in the order they act on this street."""
        if phase not in self.order:
            anchor = self.bb_player if phase == "PREFLOP" else self.dealer
            if anchor in self.seats:
                i = self.seats.index(anchor)
                self.order[phase] = self.seats[i + 1:] + self.seats[:i + 1]
            else:
                self.order[phase] = list(self.seats)
        return self.order[phase]

    def posted(self, pid):
        if pid == self.bb_player:
            return self.big_blind
        if pid == self.sb_player:
            return self.small_blind
        return 0


class OpponentModel:
    """Stats for every opponent plus a log of the hand in progress."""

    def __init__(self, me=None):
        self.me = me
        self.stats = {}                      # player id -> OpponentStats
        self.hand = None                     # HandLog of the current hand

    # ------------------------------------------------------------------ public

    def stats_for(self, pid):
        if pid not in self.stats:
            self.stats[pid] = OpponentStats()
        return self.stats[pid]

    def observe(self, raw, me=None):
        """Feed one state message. Safe to call twice with the same message."""
        me = me or self.me
        self.me = me
        players = raw.get("players") or []
        me_row = next((p for p in players if p["id"] == me), None)
        if me_row is None:
            return
        phase = raw.get("phase")
        my_cards = tuple(sorted((c.get("rank"), c.get("suit")) for c in me_row.get("hole_cards") or []
                                if c and c.get("rank") != "?"))
        if not my_cards:
            return                           # we're not dealt in: nothing to learn about our hand
        key = (raw.get("hand_number"), my_cards)

        if self.hand is None or self.hand.key != key:
            if self.hand is not None:
                self._end_hand(next_raw=raw)
            if phase not in STREETS:
                self.hand = None             # a finished hand we never saw being played
                return
            self.hand = HandLog(key, raw, me)
        hand = self.hand
        if hand.ended:
            return

        if phase in ("SHOWDOWN", "WAITING"):
            # Live server only: we can see exactly who was still in at the end.
            self._close_open_streets(raw)
            self._end_hand(next_raw=None)
            return
        if phase not in STREETS:
            return

        if phase not in hand.streets:
            rows = {p["id"]: p for p in players}
            folded_here = []
            if phase == "PREFLOP":
                # Everyone dealt in, including players who folded before our first look.
                live = [pid for pid in hand.dealt if pid != me and pid in rows
                        and not (rows[pid]["all_in"] and rows[pid]["bet"] <= hand.posted(pid))]
            elif hand.last_live is not None:
                # Opponents still in at the end of the previous street. One who has
                # folded since then folded on the old street if it still owed chips
                # there, otherwise on this new street.
                prev = [hand.streets[p] for p in STREETS if p in hand.streets][-1]
                live = []
                for pid in hand.last_live:
                    row = rows.get(pid)
                    if row is None or (row["all_in"] and not row["folded"]):
                        continue
                    if row["folded"]:
                        if prev.bets.get(pid, 0) < prev.max_bet:
                            continue          # folded on the previous street
                        folded_here.append(pid)
                    live.append(pid)
            else:
                live = [p["id"] for p in players
                        if p["id"] != me and not p["folded"] and p.get("hole_cards") and not p["all_in"]]
            self._close_open_streets(raw, still_in=folded_here)
            board = [(c["rank"], c["suit"]) for c in raw.get("community_cards") or []]
            hand.streets[phase] = StreetLog(phase, live, board)
        self._update_street(hand.streets[phase], raw)
        hand.last_live = [p["id"] for p in players
                          if p["id"] != me and not p["folded"] and p.get("hole_cards")]

        if phase != "PREFLOP" and not hand.preflop_recorded:
            self._record_preflop(final_known=True, raw=raw)

    def hero_acted(self, st, action, target):
        """Remember our own action (needed to resolve folds after we bet)."""
        hand = self.hand
        if hand is None or st.phase not in hand.streets:
            return
        street = hand.streets[st.phase]
        order = hand.action_order(st.phase)
        if st.player_id in order:
            street.hero_acted_pos = order.index(st.player_id)
        if action == "raise":
            added = target - st.me_bet
            hand.hero_last = {"phase": st.phase, "aggressive": True,
                              "stack_after": st.me_stack - added, "pot_after": st.pot + added,
                              "live": [p["id"] for p in st.players_raw
                                       if p["id"] != st.player_id and not p["folded"] and not p["all_in"]]}
            if st.player_id not in street.raisers:
                street.raisers.append(st.player_id)
            street.max_bet = max(street.max_bet, target)
            for pid in hand.hero_last["live"]:   # everyone still able to act now faces our bet
                if pid in street.live_start and pid not in street.faced_bet:
                    street.faced_bet.append(pid)
        else:
            hand.hero_last = {"phase": st.phase, "aggressive": False}

    # Roles used to build ranges ------------------------------------------------

    def preflop_role(self, pid):
        """('raiser', level) / ('caller', n_raises) / ('limper', 0) / ('blind', 0) / ('unacted', 0)."""
        hand = self.hand
        if hand is None or "PREFLOP" not in hand.streets:
            return ("unacted", 0)
        pf = hand.streets["PREFLOP"]
        if pid in pf.raisers:
            return ("raiser", pf.raisers.index(pid))
        bb = hand.big_blind
        bet = pf.bets.get(pid, 0)
        past_preflop = any(s in hand.streets for s in STREETS[1:])
        final_bet = pf.max_bet if past_preflop else bet
        if final_bet > bb or bet > bb:
            # Called a raise. How many raises happened before it decided?
            return ("caller", max(1, len(pf.raisers)))
        if bet > hand.posted(pid) or (past_preflop and pid != hand.bb_player):
            return ("limper", 0)
        if pid == hand.bb_player:
            return ("blind", 0)
        return ("unacted", 0)

    def street_role(self, pid, phase, raw=None):
        """'agg' (bet/raised), 'call' (put money in), or None, for one postflop street."""
        hand = self.hand
        if hand is None or phase not in hand.streets:
            return None
        log = hand.streets[phase]
        if pid in log.raisers:
            return "agg"
        if log.closed:
            if log.max_bet > 0 and log.live_end is not None and pid in log.live_end:
                return "call"
            return None
        if log.bets.get(pid, 0) > 0:
            return "call"
        return None

    # ---------------------------------------------------------------- internals

    def _update_street(self, log, raw):
        hand = self.hand
        players = {p["id"]: p for p in raw["players"]}
        log.max_bet = max(log.max_bet, raw.get("current_bet", 0))
        for pid, p in players.items():
            if p["bet"] > log.bets.get(pid, 0):
                log.bets[pid] = p["bet"]

        # Who bet or raised? Walk the action order: anyone whose bet is above every
        # bet before them put in a raise (exact for one trip around the table).
        running = hand.big_blind if log.phase == "PREFLOP" else 0
        for pid in hand.action_order(log.phase):
            if pid not in players or not players[pid].get("hole_cards"):
                continue
            bet = players[pid]["bet"]
            if bet > running:
                if pid not in log.raisers:
                    log.raisers.append(pid)
                running = bet
        last = raw.get("last_action") or {}
        if last.get("type") == "raise" and last.get("player") in players and last["player"] not in log.raisers:
            log.raisers.append(last["player"])

        # Who faced a bet, who folded.
        for pid in log.live_start:
            p = players.get(pid)
            if p is None:
                continue
            if raw.get("current_bet", 0) > p["bet"] and pid not in log.raisers[-1:]:
                if pid not in log.faced_bet and raw.get("current_bet", 0) > (hand.big_blind if log.phase == "PREFLOP" else 0):
                    log.faced_bet.append(pid)
            if p["folded"] and pid not in log.folded:
                log.folded.append(pid)

    def _close_open_streets(self, raw, still_in=()):
        """A later street (or the end of the hand) is visible: earlier streets are finished."""
        hand = self.hand
        live_now = [p["id"] for p in raw["players"]
                    if (not p["folded"] or p["id"] in still_in) and p.get("hole_cards")]
        for phase in STREETS:
            log = hand.streets.get(phase)
            if log is None or log.closed:
                continue
            for pid in log.live_start:
                if pid not in live_now and pid not in log.folded:
                    log.folded.append(pid)
            log.closed = True
            log.live_end = [pid for pid in log.live_start if pid in live_now]
            if phase == "PREFLOP" and not hand.preflop_recorded:
                self._record_preflop(final_known=True, raw=raw)
            self._record_postflop(log)

    def _end_hand(self, next_raw):
        hand = self.hand
        if hand is None or hand.ended:
            return
        hand.ended = True
        open_logs = [hand.streets[p] for p in STREETS if p in hand.streets and not hand.streets[p].closed]
        last_log = open_logs[-1] if open_logs else None

        # Did everyone fold to our last bet? If we bet and the hand then ended
        # without us acting again, compare our new stack with "old stack + pot".
        if last_log is not None and next_raw is not None and hand.hero_last and hand.hero_last.get("aggressive") \
                and hand.hero_last["phase"] == last_log.phase:
            me_row = next((p for p in next_raw["players"] if p["id"] == hand.me), None)
            same_match = next_raw.get("hand_number") == hand.hand_number + 1
            if me_row is not None and same_match and next_raw.get("phase") == "PREFLOP":
                total_now = me_row["stack"] + me_row["bet"]
                everyone_folded = total_now == hand.hero_last["stack_after"] + hand.hero_last["pot_after"]
                live = hand.hero_last["live"]
                if everyone_folded:
                    for pid in live:
                        last_log.fold_result[pid] = True
                        if pid not in last_log.faced_bet:
                            last_log.faced_bet.append(pid)
                        if last_log.phase == "PREFLOP" and pid in last_log.live_start and pid not in last_log.folded:
                            last_log.folded.append(pid)   # folded to our preflop raise
                elif len(live) == 1:
                    last_log.fold_result[live[0]] = False
                    if live[0] not in last_log.faced_bet:
                        last_log.faced_bet.append(live[0])

        if not hand.preflop_recorded:
            self._record_preflop(final_known=False, raw=None)
        for log in open_logs:
            self._record_postflop(log)

    def _record_preflop(self, final_known, raw):
        hand = self.hand
        hand.preflop_recorded = True
        pf = hand.streets.get("PREFLOP")
        if pf is None:
            return
        bb = hand.big_blind
        order = hand.action_order("PREFLOP")
        live_after = set()
        if final_known and raw is not None:
            live_after = {p["id"] for p in raw["players"] if not p["folded"] and p.get("hole_cards")}
        raise_happened = pf.max_bet > bb
        first_raiser = pf.raisers[0] if pf.raisers else None
        raiser_pos = order.index(first_raiser) if first_raiser in order else None

        for pid in pf.live_start:
            stats = self.stats_for(pid)
            posted = hand.posted(pid)
            bet = pf.bets.get(pid, 0)
            folded = pid in pf.folded
            continued = pid in live_after
            voluntary = bet > posted or (continued and pf.max_bet > posted)
            if voluntary:
                stats.add("vpip", True)
            elif folded:
                stats.add("vpip", False)
            else:
                continue                      # BB check, or never saw it act
            stats.add("pfr", pid in pf.raisers)

            if raise_happened and pid in pf.raisers[1:]:
                stats.add("pf_cont", True)        # faced a raise and raised again
                stats.add("pf_3bet", True)
            elif raise_happened and pid not in pf.raisers:
                pos = order.index(pid) if pid in order else -1
                if bet > bb or (continued and pf.max_bet > bb):
                    stats.add("pf_cont", True)
                    stats.add("pf_3bet", False)
                elif folded:
                    acted_after_raise = raiser_pos is not None and pos > raiser_pos
                    limped_first = bet >= bb and pid != hand.bb_player
                    if acted_after_raise or limped_first or pid == hand.bb_player:
                        stats.add("pf_cont", False)
                        stats.add("pf_3bet", False)

    def _record_postflop(self, log):
        if log.phase == "PREFLOP" or getattr(log, "recorded", False):
            return
        log.recorded = True
        hand = self.hand
        order = hand.action_order(log.phase)
        for pid in log.live_start:
            stats = self.stats_for(pid)
            acted = (log.closed or pid in log.raisers or log.bets.get(pid, 0) > 0 or pid in log.folded
                     or (log.hero_acted_pos is not None and pid in order and order.index(pid) < log.hero_acted_pos))
            if acted:
                stats.add("agg", pid in log.raisers)
            if pid in log.faced_bet:
                if pid in log.folded:
                    stats.add("fold", True)
                elif pid in log.raisers:
                    stats.add("fold", False)      # raised (or bet, then called a raise)
                elif pid in log.fold_result:
                    stats.add("fold", log.fold_result[pid])
                elif log.closed and log.live_end is not None and pid in log.live_end:
                    stats.add("fold", False)
