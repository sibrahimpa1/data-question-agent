"""Pinned answers and what changed between two runs of one. All code.

A pin keeps the SQL behind an answer and the role it runs as. Each warehouse load re-runs it; diff() lines
up the old and new rows by their label columns (channel, region, month) and reports every number that
moved, with the size of the move. A pin alerts its owner only when a move is at least the threshold, so a
load that changes nothing that matters stays quiet.
"""


def _labels(cols, rows):
    nums = [i for i in range(len(cols)) if rows and all(isinstance(r[i], (int, float)) or r[i] is None for r in rows)]
    return [i for i in range(len(cols)) if i not in nums], nums


def diff(old, new):
    """old, new: {columns, rows}. Returns [{row, column, before, after, change_pct}] for every number that moved,
    plus rows that appeared or went away (before or after is None)."""
    cols = new["columns"] if new.get("columns") else old["columns"]
    labels, nums = _labels(cols, (old.get("rows") or []) + (new.get("rows") or []))
    key = lambda r: tuple(r[i] for i in labels) if labels else ("(total)",)  # noqa: E731
    a, b = {}, {}
    for into, rows in ((a, old.get("rows") or []), (b, new.get("rows") or [])):
        for r in rows:
            into.setdefault(key(r), []).append(list(r))
    pairs = []
    for k in list(a) + [k for k in b if k not in a]:        # several rows can share a name: the ones that didn't change are set aside first
        left, right = list(a.get(k, [])), list(b.get(k, []))
        for r in a.get(k, []):
            if r in right:
                left.remove(r)
                right.remove(r)
        pairs += [(k, left[i] if i < len(left) else None, right[i] if i < len(right) else None) for i in range(max(len(left), len(right)))]
    out = []
    for k, was, now in pairs:
        name = " · ".join(str(x) for x in k)
        if was is None or now is None:
            out.append({"row": name, "column": None, "before": None if was is None else "present", "after": None if now is None else "present",
                        "change_pct": None})
            continue
        for i in nums:
            x, y = was[i], now[i]
            if x == y:
                continue
            pct = round(100.0 * (y - x) / abs(x), 1) if isinstance(x, (int, float)) and isinstance(y, (int, float)) and x else None
            out.append({"row": name, "column": cols[i], "before": x, "after": y, "change_pct": pct})
    out.sort(key=lambda c: -abs(c["change_pct"]) if c["change_pct"] is not None else -1e9)
    return out


def material(changes, threshold_pct):
    return [c for c in changes if c["change_pct"] is None or abs(c["change_pct"]) >= threshold_pct]


def explain(question, changes, load):
    """One line for the owner's alert, built only from the diff."""
    top = changes[0]
    if top["column"] is None:
        what = f"{top['row']} {'appeared' if top['before'] is None else 'is gone'}"
    else:
        row = "" if top["row"] == "(total)" else top["row"] + " "
        n = lambda v: "nothing" if v is None else f"{v:,}"  # noqa: E731
        pct = f" ({top['change_pct']:+.1f}%)" if top["change_pct"] is not None else ""      # there is no percentage of zero
        what = f"{row}{top['column'].replace('_', ' ')} {n(top['before'])} → {n(top['after'])}{pct}"
    more = f" and {len(changes) - 1} more change{'s' if len(changes) > 2 else ''}" if len(changes) > 1 else ""
    return f"“{question}” moved after load {load}: {what}{more}."
