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
    a = {key(r): r for r in old.get("rows") or []}
    b = {key(r): r for r in new.get("rows") or []}
    out = []
    for k in list(a) + [k for k in b if k not in a]:
        name = " · ".join(str(x) for x in k)
        if k not in b or k not in a:
            out.append({"row": name, "column": None, "before": None if k not in a else "present", "after": None if k not in b else "present",
                        "change_pct": None})
            continue
        for i in nums:
            x, y = a[k][i], b[k][i]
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
        what = f"{row}{top['column'].replace('_', ' ')} {top['before']:,} → {top['after']:,} ({top['change_pct']:+.1f}%)"
    more = f" and {len(changes) - 1} more change{'s' if len(changes) > 2 else ''}" if len(changes) > 1 else ""
    return f"“{question}” moved after load {load}: {what}{more}."
