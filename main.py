#!/usr/bin/env python3
"""0/1 Knapsack Blitz: exact adaptive solver (make.fun).

Reads the single batch file in /input (<id>.in) and writes one answer per
case to /output/<id>.out.  Standard input is closed and standard output is
not read by the grader, so this program does all of its I/O through those
two files.  Pure standard library, no network, deterministic.

Input format (per the bounty brief, as pinned by the kit's RULES.txt):
    T
    N W            (per case)
    weight value   (N lines per case)
Bounds: 1 <= T <= 2000, 0 <= N <= 20000 (at most 60000 items per test),
0 <= W <= 10**18, 1 <= weight <= 10**12, 0 <= value <= 10**9.

Every case meets at least one of four bounds, each with a fast exact
method (n counts the usable items, weight <= W):
    (1) n * W <= 2_000_000          -> DP over capacities
    (2) n * total value <= 2M       -> DP over values
    (3) n <= 30                     -> meet in the middle
    (4) total usable weight <= W    -> every usable item fits
This solver checks (4) first, then picks the cheapest applicable method
per case, so a batch mixing tiny and huge cases is answered fast.

Speed notes (the bounty is scored on CPU time, net of a do-nothing
control, so the inner loops matter):
  * Both DPs run their inner loop as two fused list comprehensions --
    one adding the item (``[x + v for x in ...]``) and one taking the
    element-wise best -- with no Python-level loop over cells and no
    per-element function call.  Measured locally, this beats the
    ``map(max, ...)`` / ``map(min, ...)`` form and the plain downward
    ``for`` loop by roughly 1.5x-2x on the same tables.
  * When the capacity is small, items are first deduplicated per weight:
    for a weight w at most W // w items of that weight can ever be taken,
    so only the most valuable ones are kept (exact, not a heuristic).
    The same is done per value for the value DP (keep the lightest).
  * The value DP's final scan for the largest achievable value walks the
    table top-down in blocks checked with C-level ``min``, so a large
    table costs one C pass instead of a Python loop.
  * Meet in the middle prunes subsets heavier than W while generating
    them and binary-searches the pruned right half.
"""

import os
from bisect import bisect_right

INPUT_DIR = "/input"
OUTPUT_DIR = "/output"

# A DP is only ever run while its table stays within this size; the bounty
# guarantees at least one of the four bounds holds, so one method always
# applies inside these limits.
_TABLE_LIMIT = 2_000_000
_CELL_LIMIT = 2_000_000


def _weight_dp(items, cap):
    """Max total value with capacity cap; items are (weight, value)."""
    dp = [0] * (cap + 1)
    for w, v in items:
        dp[w:] = [a if a > b else b for a, b in
                  zip(dp[w:], [x + v for x in dp[:cap + 1 - w]])]
    return dp[cap]


def _value_dp(items, cap, total_value):
    """Min weight for each exact total value; max value fitting in cap."""
    inf = 1 << 62
    dp = [inf] * (total_value + 1)
    dp[0] = 0
    for w, v in items:
        dp[v:] = [a if a < b else b for a, b in
                  zip(dp[v:], [x + w for x in dp[:total_value + 1 - v]])]
    # Largest x with dp[x] <= cap, scanning top-down in C-speed blocks.
    block = 4096
    hi = total_value
    while hi >= 0:
        lo = hi - block + 1
        if lo < 0:
            lo = 0
        if min(dp[lo:hi + 1]) <= cap:
            for x in range(hi, lo - 1, -1):
                if dp[x] <= cap:
                    return x
        hi = lo - 1
    return 0


def _subset_sums(items, cap):
    """All (weight, value) subset sums of items, pruned to weight <= cap."""
    sums = [(0, 0)]
    for w, v in items:
        sums += [(sw + w, sv + v) for sw, sv in sums if sw + w <= cap]
    return sums


def _meet_in_middle(items, cap):
    """Exact meet in the middle for a small number of items."""
    half = len(items) // 2
    left = _subset_sums(items[:half], cap)
    right = _subset_sums(items[half:], cap)
    right.sort()
    rw = []
    rv = []
    best = -1
    for w, v in right:
        if v > best:
            best = v
            rw.append(w)
            rv.append(v)
    ans = 0
    for w, v in left:
        i = bisect_right(rw, cap - w) - 1
        if i >= 0 and v + rv[i] > ans:
            ans = v + rv[i]
    return ans


def _frontier(items, cap):
    """Pareto-frontier DP (safety net; exact, used only if no bound above
    applies, which the bounty guarantees never happens)."""
    pts = [(0, 0)]
    for w, v in items:
        cand = [(pw + w, pv + v) for pw, pv in pts if pw + w <= cap]
        merged = sorted(pts + cand)
        pruned = []
        best = -1
        for pw, pv in merged:
            if pv > best:
                best = pv
                pruned.append((pw, pv))
        pts = pruned
    return pts[-1][1] if pts else 0


def _dedup_weight(items, cap):
    """Per weight w keep only the W // w most valuable items: at most that
    many of weight w can fit in the knapsack, and among equal weights the
    most valuable ones always dominate.  Exact."""
    by_w = {}
    for w, v in items:
        bucket = by_w.get(w)
        if bucket is None:
            by_w[w] = [v]
        else:
            bucket.append(v)
    out = []
    for w, vs in by_w.items():
        k = cap // w
        if len(vs) > k:
            vs.sort(reverse=True)
            vs = vs[:k]
        out.extend((w, v) for v in vs)
    return out


def _dedup_value(items, total_value):
    """Per value v keep only the total_value // v lightest items: at most
    that many of value v can fit in the value budget, and among equal
    values the lightest ones always dominate.  Exact."""
    by_v = {}
    for w, v in items:
        bucket = by_v.get(v)
        if bucket is None:
            by_v[v] = [w]
        else:
            bucket.append(w)
    out = []
    for v, ws in by_v.items():
        k = total_value // v
        if len(ws) > k:
            ws.sort()
            ws = ws[:k]
        out.extend((w, v) for w in ws)
    return out


def solve_case(raw, cap):
    """Maximum total value for one case; raw is a list of (weight, value)."""
    free = 0
    usable = []
    for w, v in raw:
        if w == 0:
            if v > 0:
                free += v
        elif w <= cap and v > 0:
            usable.append((w, v))
    n = len(usable)
    if n == 0:
        return free
    total_w = 0
    total_v = 0
    for w, v in usable:
        total_w += w
        total_v += v
    if total_w <= cap:
        return free + total_v

    if n <= 30:
        # Cheapest of the three exact methods.  A DP cell costs ~1 unit
        # (C-level operations); a meet-in-the-middle subset costs ~8
        # (Python-level tuple work), hence the factor below.
        cw = n * cap if cap <= _TABLE_LIMIT else None
        cv = n * total_v if total_v <= _TABLE_LIMIT else None
        cm = 1 << (n // 2 + 1)
        if cw is not None and cw <= 8 * cm and (cv is None or cw <= cv):
            return free + _weight_dp(usable, cap)
        if cv is not None and cv <= 8 * cm:
            return free + _value_dp(usable, cap, total_v)
        return free + _meet_in_middle(usable, cap)

    cw = n * cap if cap <= _TABLE_LIMIT else None
    cv = n * total_v if total_v <= _TABLE_LIMIT else None
    if cw is not None and (cv is None or cw <= cv):
        items = _dedup_weight(usable, cap) if n >= 50 else usable
        return free + _weight_dp(items, cap)
    if cv is not None:
        items = _dedup_value(usable, total_v) if n >= 50 else usable
        kept_v = 0
        for _, v in items:
            kept_v += v
        return free + _value_dp(items, cap, kept_v)
    if n <= 34:
        return free + _meet_in_middle(usable, cap)
    return free + _frontier(usable, cap)


def main():
    names = [f for f in os.listdir(INPUT_DIR) if f.endswith(".in")]
    if not names:
        names = [f for f in os.listdir(INPUT_DIR)
                 if os.path.isfile(os.path.join(INPUT_DIR, f))]
    name = sorted(names)[0]
    with open(os.path.join(INPUT_DIR, name), "rb") as fh:
        nums = list(map(int, fh.read().split()))
    pos = 0
    t = nums[0]
    pos = 1
    out = []
    append = out.append
    for _ in range(t):
        n = nums[pos]
        cap = nums[pos + 1]
        pos += 2
        raw = [(nums[pos + 2 * i], nums[pos + 2 * i + 1])
               for i in range(n)]
        pos += 2 * n
        append(str(solve_case(raw, cap)))
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(os.path.join(OUTPUT_DIR, name[:-3] + ".out"), "w") as fh:
        fh.write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
