"""
Hand ranges: which two cards an opponent probably holds.

A "range" here is a list of every two-card combo the opponent could hold, each
with a weight (1.0 = fully possible, near 0 = very unlikely). It starts from all
combos that don't use a card we can see (our hole cards and the board), and is
narrowed by what the opponent did:

  * before the flop: keep the top X% of starting hands, where X comes from the
    opponent model (e.g. a player who raises 6% of hands and just raised keeps
    only the top ~6%);
  * on each later street where it bet or called: keep the top Y% of the hands
    still in its range, ranked by how strong they are on that board (draws to a
    flush or straight count as fairly strong too).

The cut-offs are "soft" (weights fade out instead of jumping to 0) so a wrong
guess about an opponent only costs a little.
"""

import math
from bisect import bisect_left

from treys import Evaluator

from .cards import to_treys
from .preflop import ALL_COMBOS, COMBO_PERCENTILE

_evaluator = Evaluator()
_TREYS = [to_treys(c) for c in range(52)]

# How quickly a weight fades past the cut-off (in percentile units).
SOFTNESS = 0.06


# Opponents don't rank hands exactly the way we do (and some barely rank them at
# all), so every hand outside the cut-off keeps at least this much weight.
import os
FLOOR = float(os.environ.get("BOT_FUZZ", "0.1"))


def fade(position, width):
    """1.0 inside the kept part of a range, fading smoothly to FLOOR outside it."""
    if position <= width:
        return 1.0
    return FLOOR + (1.0 - FLOOR) * math.exp(-(position - width) / SOFTNESS)


def live_combos(dead):
    """All 2-card combos that don't use a dead (visible) card."""
    dead = set(dead)
    return [c for c in ALL_COMBOS if c[0] not in dead and c[1] not in dead]


def preflop_weights(combos, width):
    width = max(0.02, min(1.0, width))
    return [fade(COMBO_PERCENTILE[c], width) for c in combos]


# ------------------------------------------------------------ board strength

_STRAIGHT_WINDOWS = [0b11111 << low for low in range(10)]    # bit 0 = ace-low, bit 1 = 2, ... bit 13 = A


def _rank_mask(ranks):
    mask = 0
    for r in ranks:
        mask |= 1 << (r + 1)
        if r == 12:
            mask |= 1
    return mask


def _has_straight(mask):
    return any(mask & w == w for w in _STRAIGHT_WINDOWS)


def _straight_outs(mask):
    """How many missing ranks would complete a straight (2+ means open-ended or double gutshot)."""
    if _has_straight(mask):
        return 0
    outs = 0
    for r in range(13):
        extra = 1 << (r + 1)
        if r == 12:
            extra |= 1
        if mask & extra:
            continue
        if _has_straight(mask | extra):
            outs += 1
    return outs


_strength_cache = {}


def board_strength(combos, board, dead):
    """
    For each combo: its strength on this board as a percentile among all the
    combos (0.0 = strongest, 1.0 = weakest), with flush and straight draws
    moved up on the flop and turn. `dead` = the cards used to build `combos`
    (only used as the cache key: results are reused within a hand).
    """
    key = (tuple(sorted(dead)), tuple(board))
    cached = _strength_cache.get(key)
    if cached is not None:
        return cached

    board_t = [_TREYS[c] for c in board]
    scores = [_evaluator.evaluate(board_t, [_TREYS[a], _TREYS[b]]) for a, b in combos]  # lower = better
    order = sorted(range(len(combos)), key=scores.__getitem__)
    pct = [0.0] * len(combos)
    n = len(combos)
    i = 0
    while i < n:                       # equal scores share the same percentile
        j = i
        while j + 1 < n and scores[order[j + 1]] == scores[order[i]]:
            j += 1
        value = ((i + j) / 2 + 0.5) / n
        for k in range(i, j + 1):
            pct[order[k]] = value
        i = j + 1

    if len(board) < 5:
        suit_count = [0, 0, 0, 0]
        for c in board:
            suit_count[c % 4] += 1
        board_ranks = [c // 4 for c in board]
        board_mask = _rank_mask(board_ranks)
        outs_cache = {}
        for idx, (a, b) in enumerate(combos):
            flush_draw = False
            for s in {a % 4, b % 4}:
                if suit_count[s] + (a % 4 == s) + (b % 4 == s) == 4:
                    flush_draw = True
            pair = (a // 4, b // 4)
            outs = outs_cache.get(pair)
            if outs is None:
                outs = _straight_outs(board_mask | _rank_mask(pair))
                outs = outs if outs > _straight_outs(board_mask) else 0
                outs_cache[pair] = outs
            if flush_draw and outs >= 1:
                pct[idx] = min(pct[idx], 0.15)
            elif flush_draw or outs >= 2:
                pct[idx] = min(pct[idx], 0.35)
            elif outs == 1:
                pct[idx] = min(pct[idx], 0.60)

    if len(_strength_cache) > 64:
        _strength_cache.clear()
    _strength_cache[key] = pct
    return pct


def narrow(weights, strength, width):
    """
    Keep the strongest `width` share of the range (by weight), fading the rest.
    `strength` is board_strength() for the same combos.
    """
    width = max(0.05, min(1.0, width))
    if width >= 0.999:
        return weights
    order = sorted(range(len(weights)), key=strength.__getitem__)
    total = sum(weights)
    if total <= 0:
        return weights
    out = list(weights)
    running = 0.0
    for idx in order:
        w = weights[idx]
        position = (running + w / 2) / total      # where this combo sits inside the range
        running += w
        out[idx] = w * fade(position, width)
    return out


class Range:
    """An opponent's weighted range, ready for fast random sampling."""

    __slots__ = ("combos", "cum", "total", "p_in")

    def __init__(self, combos, weights, p_in=1.0):
        self.combos = combos
        cum = []
        running = 0.0
        for w in weights:
            running += w
            cum.append(running)
        if running <= 0:                 # nothing left: fall back to "any hand"
            cum = list(range(1, len(combos) + 1))
            running = float(len(combos))
        self.cum = cum
        self.total = running
        self.p_in = p_in                 # chance this opponent is still in the pot (see equity.py)

    def sample(self, rng, used):
        """A random combo from the range that doesn't use a card in `used`."""
        combos, cum, total = self.combos, self.cum, self.total
        for _ in range(25):
            combo = combos[min(bisect_left(cum, rng.random() * total), len(combos) - 1)]
            if combo[0] not in used and combo[1] not in used:
                return combo
        free = [c for c in combos if c[0] not in used and c[1] not in used]
        return rng.choice(free) if free else None
