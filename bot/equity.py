"""Monte Carlo equity estimation. No server, no JSON — just ints."""

import random
from treys import Evaluator
from .cards import FULL_DECK, to_treys

_evaluator = Evaluator()


def monte_carlo_equity(hole, board, n_opponents, n_sims=3000):
    """
    hole: list of 2 ints (0..51)
    board: list of 0, 3, 4, or 5 ints
    n_opponents: int >= 1
    Returns equity in [0, 1] = P(win) + 0.5 * P(tie).
    """
    if n_opponents < 1:
        return 1.0

    known = set(hole) | set(board)
    deck = [c for c in FULL_DECK if c not in known]

    board_needed = 5 - len(board)
    cards_to_draw = 2 * n_opponents + board_needed
    if cards_to_draw > len(deck):
        return 0.5  # shouldn't happen; defensive

    treys_hole = [to_treys(c) for c in hole]
    treys_board = [to_treys(c) for c in board]

    wins = ties = 0
    sample = random.sample

    for _ in range(n_sims):
        draws = sample(deck, cards_to_draw)

        idx = 0
        opp_hands = []
        for _ in range(n_opponents):
            opp_hands.append((to_treys(draws[idx]), to_treys(draws[idx + 1])))
            idx += 2
        full_board = treys_board + [to_treys(c) for c in draws[idx:]]

        my_score = _evaluator.evaluate(full_board, treys_hole)

        # Only compute opponent scores; skip if already lost
        beaten = False
        tied = False
        for oh in opp_hands:
            s = _evaluator.evaluate(full_board, list(oh))
            if s < my_score:            # treys: lower is better
                beaten = True
                break
            if s == my_score:
                tied = True
        if beaten:
            continue
        if tied:
            ties += 1
        else:
            wins += 1

    return (wins + 0.5 * ties) / n_sims

# ---------------------------------------------------------------------------
# Bot v2: equity against opponents' estimated RANGES instead of random hands.
# ---------------------------------------------------------------------------

import time as _time

_TREYS = [to_treys(c) for c in range(52)]


def range_equity(hole, board, ranges, n_sims, rng=random, need_opponent=False, deadline=None):
    """
    hole:   our 2 cards (ints 0..51); board: 0, 3, 4 or 5 ints
    ranges: one bot.ranges.Range per opponent. Range.p_in < 1 means the
            opponent only stays in that share of the time (e.g. a player still
            to act who may fold); each simulation decides separately.
    need_opponent: if True, simulations where every opponent dropped out are
            redrawn, giving "equity when someone continues".
    deadline: time.perf_counter() value to stop at (keeps us under the server's turn timer).

    Returns equity in [0, 1]: wins + a fair share of ties.
    """
    hole_t = [_TREYS[c] for c in hole]
    board = list(board)
    need = 5 - len(board)
    known = set(hole) | set(board)
    evaluate = _evaluator.evaluate
    random_ = rng.random
    total = 0.0
    done = 0

    for i in range(n_sims):
        if deadline is not None and i % 32 == 31 and _time.perf_counter() > deadline:
            break
        used = set(known)
        opp_hands = []
        for _attempt in range(20):
            for r in ranges:
                if r.p_in < 1.0 and random_() >= r.p_in:
                    continue
                combo = r.sample(rng, used)
                if combo is None:
                    continue
                used.add(combo[0])
                used.add(combo[1])
                opp_hands.append(combo)
            if opp_hands or not need_opponent:
                break
        if not opp_hands:
            total += 1.0
            done += 1
            continue

        runout = []
        while len(runout) < need:
            c = int(random_() * 52)
            if c not in used:
                used.add(c)
                runout.append(c)
        full_board = [_TREYS[c] for c in board + runout]

        mine = evaluate(full_board, hole_t)
        tied = 0
        lost = False
        for a, b in opp_hands:
            score = evaluate(full_board, [_TREYS[a], _TREYS[b]])
            if score < mine:                 # treys: lower is better
                lost = True
                break
            if score == mine:
                tied += 1
        if not lost:
            total += 1.0 / (tied + 1)
        done += 1

    return total / done if done else 0.5
