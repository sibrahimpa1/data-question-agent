"""Why a number moved, what it would have been, and where it is heading. All arithmetic, no model.

- tree(): splits a change by region, category and so on. The parts always add up to the change exactly. An amount splits
  into each segment's own difference; a ratio into each segment's own movement and the shift in its weight. Any part can be
  split again, and stays in the units of the change at the top.
- trail(): follows the split that is least like "everyone moved together", so a promotion in one corner is found and an
  even drop isn't blamed on whoever is biggest.
- noise(): how much this number moves in an ordinary month. A change inside that range isn't worth explaining.
- scenario(): re-prices the real order lines with a different discount, volume or cost.
- forecast(): several simple methods compete on the past; the one that would have missed least draws the future, and its
  misses set the range.
"""
import math
import statistics

from . import semantic as S

SPLITS = ("region", "category", "channel", "segment", "product")


def _dims_for(metric, used):
    if metric == "customers":           # one customer buys through several channels; only what describes the customer adds up
        return [d for d in ("region", "segment") if d not in used]
    line_ok = not S.METRICS[metric].get("distinct")        # an order can hold several categories, so orders don't add up across them
    return [d for d in SPLITS if d not in used and (line_ok or not S.DIMS[d].get("line"))]


def _parts(spec, rng, ctx, by=None):
    """{segment: (num, den)} for one period, unrounded."""
    r = ctx.run(S.compile_sql(dict(spec, by=[by] if by else []), rng, ctx, by=[by] if by else [], parts=True), max_rows=5000)
    if not r["ok"]:
        raise PermissionError(S.why_refused(r))
    k = 1 if by else 0
    return {(row[0] if by else None): (row[k] or 0.0, (row[k + 1] or 0.0) if len(row) > k + 1 else None) for row in r["rows"]}


def _ratio(p, scale):
    return scale * p[0] / p[1] if p[1] else None


def _narrow(spec, path):
    where = {k: list(v) for k, v in spec["where"].items()}
    for step in path:
        where[step["dim"]] = [step["is"]]
    return dict(spec, where=where)


def _split(spec, rngs, ctx, dim, weight):
    """One node's change split over one dimension: [{is, was, now, own, shift, total, share}]."""
    m = S.METRICS[spec["metric"]]
    a, b = (_parts(spec, r, ctx, dim) for r in rngs)
    out, ratio, scale = [], bool(m.get("den")), 100.0 if m["unit"] == "pct" else 1.0
    if not ratio:
        base = sum(v[0] for v in a.values())
        for k in sorted(set(a) | set(b)):
            x, y = a.get(k, (0.0,))[0], b.get(k, (0.0,))[0]
            out.append({"is": k, "was": x, "now": y, "own": y - x, "shift": 0.0, "total": y - x, "share": x / base if base else 0.0})
        return out
    da, db = sum(v[1] for v in a.values()), sum(v[1] for v in b.values())
    if not da or not db:
        return []
    avg = scale * (sum(v[0] for v in a.values()) / da + sum(v[0] for v in b.values()) / db) / 2
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k, (0.0, 0.0)), b.get(k, (0.0, 0.0))
        sa, sb, ra, rb = x[1] / da, y[1] / db, _ratio(x, scale), _ratio(y, scale)
        if ra is None and rb is None:
            continue
        ra, rb = rb if ra is None else ra, ra if rb is None else rb      # new or gone: all of it is a change of weight
        own, shift = weight * (sa + sb) / 2 * (rb - ra), weight * (sb - sa) * ((ra + rb) / 2 - avg)
        out.append({"is": k, "was": ra, "now": rb, "own": own, "shift": shift, "total": own + shift, "share": sa, "weight": weight * (sa + sb) / 2})
    return out


def _odd(parts):
    """How far a split is from "everyone moved in proportion": 0 when they did, up to 1 when one segment did it all."""
    moved = sum(abs(p["total"]) for p in parts)
    if moved < 1e-9 or len(parts) < 2:
        return 0.0
    return max(abs(p["total"]) / moved - p["share"] for p in parts)


def _factors(spec, rngs, ctx, weight):
    """What a change is made of inside one node: customers, orders, basket and price for revenue; price against cost for margin."""
    metric, sp = spec["metric"], dict(spec, by=[])
    if metric in ("revenue", "booked"):
        raw = []
        for r in rngs:
            needs, where = S.conditions(sp, r, ctx)
            row = ctx.run(f"SELECT COUNT(DISTINCT o.customer_id), COUNT(DISTINCT o.id), SUM(oi.qty), SUM({S.LIST}), SUM({S.NET}) " + S.source(needs | {"oi"}, where))["rows"][0]
            raw.append(row)
        if any(not v for row in raw for v in row):
            return []
        chain = [("Customers buying", 0, None), ("Orders per customer", 1, 0), ("Units per order", 2, 1), ("List price of the mix", 3, 2), ("Share of list price kept", 4, 3)]
        x, y = raw[0][4], raw[1][4]
        mean = x if abs(y - x) < 1e-9 else (y - x) / math.log(y / x)       # logarithmic mean: the parts add up exactly, in any order
        out = []
        for name, top, bottom in chain:
            f = [row[top] / (row[bottom] if bottom is not None else 1) for row in raw]
            out.append({"is": name, "was": f[0], "now": f[1], "total": mean * math.log(f[1] / f[0]), "unit": "pct" if top == 4 else "money" if top == 3 else "count" if top == 0 else "ratio"})
        out[-1].update(was=100 * out[-1]["was"], now=100 * out[-1]["now"])
        return out
    if metric == "margin":
        raw = []
        for r in rngs:
            needs, where = S.conditions(sp, r, ctx)
            raw.append(ctx.run(f"SELECT SUM({S.LIST}), SUM({S.NET}), SUM(oi.qty*p.unit_cost) " + S.source(needs | {"oi", "p"}, where))["rows"][0])
        if any(not v for row in raw for v in row):
            return []
        (la, na, ca), (lb, nb, cb) = raw                # margin = 1 - (cost / list) / (net / list)
        ka, kb, pa, pb = ca / la, cb / lb, na / la, nb / lb
        price, cost = -(ka + kb) / 2 * (1 / pb - 1 / pa), -(kb - ka) * (1 / pa + 1 / pb) / 2
        return [{"is": "Discount given", "was": 100 * (1 - pa), "now": 100 * (1 - pb), "total": 100 * weight * price, "unit": "pct"},
                {"is": "Cost as a share of list price", "was": 100 * ka, "now": 100 * kb, "total": 100 * weight * cost, "unit": "pct"}]
    return []


def _round(parts, unit):
    n = 2 if unit == "pct" else 0 if unit == "count" else 2
    for p in parts:
        for k in ("was", "now", "own", "shift", "total"):
            if k in p:
                p[k] = round(p[k], 2 if p.get("unit") in ("ratio", "pct") else n) + 0.0      # no "-0.0"
        p.pop("weight", None)
        if "share" in p:
            p["share"] = round(100 * p["share"], 1)
    return parts


def _ranges(spec, ctx):
    last = S.facts(ctx)["last"]
    rng = S.resolve(spec["period"], last)
    return S.before(rng, spec.get("compare") or "previous", last), rng


def tree(spec, ctx, path=()):
    """The node at the end of `path` ([{dim, is}, ...]): its change, every way to split it, and what it is made of."""
    m = S.METRICS[spec["metric"]]
    path = [{"dim": p["dim"], "is": p["is"]} for p in path]
    if len(path) > 4 or any(p["dim"] not in _dims_for(spec["metric"], ()) for p in path):
        raise S.Bad("unknown step")
    S.check(_narrow(spec, path), ctx)
    rngs, scale, weight = _ranges(spec, ctx), 100.0 if m["unit"] == "pct" else 1.0, 1.0
    try:
        for i, step in enumerate(path):       # how much one point in this segment counts at the top
            if m.get("den"):
                part = next((p for p in _split(_narrow(spec, path[:i]), rngs, ctx, step["dim"], weight) if p["is"] == step["is"]), None)
                weight = part["weight"] if part else 0.0
        here = _narrow(spec, path)
        a, b = (_parts(here, r, ctx).get(None, (0.0, 0.0)) for r in rngs)
        was, now = (_ratio(a, scale), _ratio(b, scale)) if m.get("den") else (a[0], b[0])
        if was is None or now is None:
            return {"kind": "empty"}
        used = {p["dim"] for p in path} | {d for d, v in here["where"].items() if len(v) == 1}
        splits = []
        for dim in _dims_for(spec["metric"], used):
            parts = _split(here, rngs, ctx, dim, weight)
            if len(parts) > 1:
                splits.append({"dim": dim, "odd": round(_odd(parts), 3), "parts": sorted(parts, key=lambda p: (p["total"] if now < was else -p["total"], p["is"]))})
        splits.sort(key=lambda s: (-s["odd"], s["dim"]))
        factors = _factors(here, rngs, ctx, weight)
    except PermissionError as e:
        return {"kind": "refused", "why": str(e)}
    unit = m["unit"]
    for s in splits:
        _round(s["parts"], unit)
    return {"kind": "tree", "metric": spec["metric"], "name": m["name"], "unit": unit, "path": path, "was": round(was, 2), "now": round(now, 2),
            "change": round(now - was, 2), "at_top": round(weight * (now - was), 2), "periods": [S.period_name(rngs[0]), S.period_name(rngs[1])],
            "splits": splits, "factors": _round(factors, unit)}


def trail(spec, ctx, depth=3):
    """The steps from the whole change to the corner it came from. Stops when a level has no one segment standing out."""
    path, steps, top = [], [], None
    for _ in range(depth):
        t = tree(spec, ctx, path)
        if t["kind"] != "tree":
            return t if not steps else dict(top, steps=steps)
        top = top or t
        if not t["splits"] or t["splits"][0]["odd"] < 0.2:
            break
        s, whole = t["splits"][0], top["change"]
        p = max(s["parts"], key=lambda p: (p["total"] * (1 if whole >= 0 else -1), p["is"]))
        if whole == 0 or p["total"] / whole < 0.25 or abs(p.get("own", 0)) < abs(p.get("shift", 0)):
            break
        path.append({"dim": s["dim"], "is": p["is"]})
        steps.append({"dim": s["dim"], "is": p["is"], "was": p["was"], "now": p["now"], "total": p["total"], "of": round(100.0 * p["total"] / whole)})
    end = tree(spec, ctx, path) if steps else top
    fac = max(end["factors"], key=lambda f: abs(f["total"]), default=None) if end["kind"] == "tree" else None
    return dict(top, steps=steps, cause=fac, noise=noise(spec, ctx), text=_say(top, steps, fac))


def _say(top, steps, fac):
    if top["change"] == 0:
        return "Nothing moved."
    if not steps:
        return "It moved across the board; no one part stands out."
    u, last = top["unit"], steps[-1]
    where, what = [x["is"] for x in steps if x["dim"] == "region"], [x["is"] for x in reversed(steps) if x["dim"] != "region"]
    name, way = " in ".join([", ".join(what)] * bool(what) + where), "fall" if top["change"] < 0 else "rise"
    s = f"{name} accounts for {'nearly all' if 90 <= last['of'] <= 115 else str(last['of']) + '%'} of the {way}" if last["of"] <= 115 else \
        f"{name} {'fell' if way == 'fall' else 'rose'} by more than the whole change; other parts moved the other way"
    s += f": {S.show(last['was'], u)} to {S.show(last['now'], u)}."
    if fac:
        s += f" Mostly {fac['is'][0].lower() + fac['is'][1:]}, {_fshow(fac['was'], fac['unit'])} to {_fshow(fac['now'], fac['unit'])}."
    return s


def _fshow(v, unit):
    return f"{v:.2f}" if unit == "ratio" else S.show(v, unit)


def months(spec, ctx):
    """Every whole month of a metric: [(yyyy-mm, num, den)]."""
    f = S.facts(ctx)
    last = S.resolve({"rel": "months", "n": 1}, f["last"])[1]
    first = S._d(f["first"])
    first = first if first.day == 1 else S._add_months(first, 1)
    r = ctx.run(S.compile_sql(dict(spec, by=["month"]), (first, last), ctx, parts=True), max_rows=500)
    if not r["ok"]:
        raise PermissionError(S.why_refused(r))
    return [(row[0], row[1] or 0.0, row[2] if len(row) > 2 else None) for row in r["rows"]], first, last


def _series(spec, ctx):
    rows, first, last = months(spec, ctx)
    m = S.METRICS[spec["metric"]]
    scale, got = (100.0 if m["unit"] == "pct" else 1.0), {r[0]: r for r in rows}
    out, d = [], first
    while d <= last:
        k = f"{d.year}-{d.month:02d}"
        _, n, q = got.get(k, (k, 0.0, 0.0 if m.get("den") else None))
        out.append((k, (scale * n / q if q else None) if m.get("den") else n))
        d = S._add_months(d, 1)
    return out


def noise(spec, ctx):
    """The usual month-to-month move, over the year before the period. None when the period isn't one whole month."""
    a, b = S.resolve(spec["period"], S.facts(ctx)["last"])
    if a.day != 1 or b != S._eom(a) or spec.get("compare") not in (None, "previous"):
        return None
    try:
        vals = [v for k, v in _series(spec, ctx) if k <= f"{a.year}-{a.month:02d}"][-14:]
    except PermissionError:
        return None
    if len(vals) < 8 or any(v is None for v in vals) or S.METRICS[spec["metric"]]["unit"] != "pct" and any(v <= 0 for v in vals):
        return None
    pct = S.METRICS[spec["metric"]]["unit"] == "pct"
    moves = [abs(y - x) if pct else abs(100.0 * (y - x) / x) for x, y in zip(vals, vals[1:])]
    usual, now = sorted(moves[:-1]), moves[-1]
    high = usual[min(len(usual) - 1, math.ceil(0.9 * len(usual)) - 1)]
    return {"usual": round(statistics.median(usual), 1), "high": round(high, 1), "now": round(now, 1), "unusual": now > high, "unit": "points" if pct else "percent"}


# ---------------------------------------------------------------- what if

LEVERS = {"discount": (0, 90), "volume": (-90, 300), "cost": (-90, 300)}


def _levers(levers, ctx):
    if not isinstance(levers, list) or not 0 < len(levers) <= 6:
        raise S.Bad("one to six changes")
    out = []
    for lv in levers:
        if not isinstance(lv, dict) or lv.get("what") not in LEVERS or isinstance(lv.get("to"), bool) or not isinstance(lv.get("to"), (int, float)):
            raise S.Bad("a change needs what and to")
        lo, hi = LEVERS[lv["what"]]
        if not lo <= lv["to"] <= hi:
            raise S.Bad(f"{lv['what']} goes from {lo} to {hi}")
        where = S._members(lv.get("where") or {}, "where", ctx)
        if set(where) - {"region", "category", "channel", "segment", "product"}:
            raise S.Bad("that change can't be made for one customer")
        out.append({"what": lv["what"], "to": float(lv["to"]), "where": where})
    return out


def scenario(spec, ctx, levers, response=0.0):
    """The period again with a different discount (to N%), volume or unit cost (by N%) for part of the business.
    `response` is how strongly buyers react to price: at 1.5, a price 10% lower sells about 15% more."""
    _response(response)
    levers = _levers(levers, ctx)
    got = _lines(spec, ctx, sorted({d for lv in levers for d in lv["where"]}))
    return got if isinstance(got, dict) else _reprice(got, levers, response)


def _response(r):
    if isinstance(r, bool) or not isinstance(r, (int, float)) or not 0 <= r <= 5:
        raise S.Bad("buyer response goes from 0 to 5")


def _lines(spec, ctx, dims):
    """The period's order lines, summed by `dims` and discount: (rows, dims, whether cost could be read, the period's name)."""
    rng = S.resolve(spec["period"], S.facts(ctx)["last"])
    sp = dict(spec, metric="revenue" if S.owner_of_rules(spec["metric"]) == "revenue" else spec["metric"], by=[])
    needs, where = S.conditions(sp, rng, ctx)
    needs |= {"oi", "p"}.union(*[S.DIMS[d]["needs"] for d in dims])
    head = ", ".join([S.DIMS[d]["sql"] for d in dims] + ["oi.discount", "SUM(oi.qty)", f"SUM({S.LIST})"])
    group = " GROUP BY " + ",".join(str(i + 1) for i in range(len(dims) + 1))
    r = ctx.run(f"SELECT {head}, SUM(oi.qty*p.unit_cost) " + S.source(needs, where) + group, max_rows=20_000)
    sees_cost = r["ok"]
    if not r["ok"]:         # someone who can't read cost still gets the revenue side
        r = ctx.run(f"SELECT {head} " + S.source(needs, where) + group, max_rows=20_000)
        if not r["ok"]:
            return {"kind": "refused", "why": S.why_refused(r)}
    if not r["rows"]:
        return {"kind": "empty"}
    return r["rows"], dims, sees_cost, S.period_name(rng)


def _reprice(lines, levers, response):
    rows, dims, sees_cost, period = lines
    zero = lambda: {"units": 0.0, "list": 0.0, "net": 0.0, "cost": 0.0}  # noqa: E731
    was, now, slice_was, slice_now, deeper = zero(), zero(), zero(), zero(), False
    for row in rows:
        at, (disc, units, lst) = dict(zip(dims, row)), row[len(dims):len(dims) + 3]
        cost = row[-1] if sees_cost else 0.0
        d2, vol, c2, hit = disc, 1.0, cost, False
        for lv in levers:
            if any(at[k] not in v for k, v in lv["where"].items()):
                continue
            if lv["what"] == "discount":
                d2, hit = lv["to"] / 100.0, True
            elif lv["what"] == "volume":
                vol *= 1 + lv["to"] / 100.0
            else:
                c2 *= 1 + lv["to"] / 100.0
        if response and d2 != disc and disc < 1:       # what was given away has no price to react to
            vol *= ((1 - d2) / (1 - disc)) ** -response
        old = {"units": units, "list": lst, "net": lst * (1 - disc), "cost": cost}
        new = {"units": units * vol, "list": lst * vol, "net": lst * vol * (1 - d2), "cost": c2 * vol}
        for k in was:
            was[k] += old[k]
            now[k] += new[k]
            if hit:
                slice_was[k] += old[k]
                slice_now[k] += new[k]
        deeper |= hit and vol > 0
    f = lambda t: dict({"revenue": round(t["net"], 2), "units": round(t["units"], 1), "discount": round(100 * (1 - t["net"] / t["list"]), 1) if t["list"] else 0.0},  # noqa: E731
                       **({"profit": round(t["net"] - t["cost"], 2), "margin": round(100 * (1 - t["cost"] / t["net"]), 1) if t["net"] else None} if sees_cost else {}))
    out = {"kind": "scenario", "period": period, "was": f(was), "now": f(now), "levers": levers, "response": response, "sees_cost": sees_cost}
    if deeper and sees_cost and slice_now["units"] and slice_was["units"]:
        per_unit = (slice_now["net"] - slice_now["cost"]) / slice_now["units"]
        before_profit = slice_was["net"] - slice_was["cost"]
        out["break_even"] = round(100 * (before_profit / per_unit / slice_was["units"] - 1), 1) if per_unit > 0 else None
        out["loses_on_each"] = per_unit <= 0
    return out


# ---------------------------------------------------------------- what it would take

GOALS = {"revenue": "revenue", "booked": "revenue", "profit": "profit", "margin": "margin"}


def target(spec, ctx, goal=None, response=0.0):
    """The other way round: a figure to reach, and the smallest change of each kind that reaches it. Tried in the corner the
    last change came from and across everything asked about. Each answer is found by re-pricing the real order lines, so
    putting it into scenario() gives the same figure. Without a goal it aims for the period before."""
    key = GOALS.get(spec["metric"])
    if not key:
        raise S.Bad("a target needs net revenue, booked revenue, gross profit or gross margin")
    _response(response)
    if goal is not None and (isinstance(goal, bool) or not isinstance(goal, (int, float)) or not math.isfinite(goal) or abs(goal) > 1e12):
        raise S.Bad("the target is a number")
    unit, flat = S.METRICS[spec["metric"]]["unit"], dict(spec, by=[])
    a = S.run(dict(flat, compare=spec.get("compare") or "previous"), ctx)
    if a["kind"] != "answer":
        return {"kind": "refused", "why": a["why"]}
    if a["empty"]:
        return {"kind": "empty"}
    goal = a["was"] if goal is None else goal
    if goal is None:
        return {"kind": "empty"}
    goal, up = round(float(goal), 1 if unit == "pct" else 2), goal > a["total"]
    out = {"kind": "target", "metric": spec["metric"], "name": S.METRICS[spec["metric"]]["name"], "unit": unit, "now": a["total"], "goal": goal,
           "before": a["was"], "before_name": a["previous"][2], "period": a["period"][2], "response": response, "ways": []}
    if goal == a["total"]:
        return out
    t = trail(spec, ctx)
    corner = {s["dim"]: [s["is"]] for s in t.get("steps") or []} if t["kind"] == "tree" else {}
    for where in ([corner] if corner else []) + [{}]:
        lines = _lines(flat, ctx, sorted(where))
        if isinstance(lines, dict):
            return lines
        mine = [r for r in lines[0] if all(r[lines[1].index(d)] in v for d, v in where.items())]
        n = len(lines[1])
        lst = sum(r[n + 2] for r in mine)
        disc = round(100 * sum(r[n] * r[n + 2] for r in mine) / lst, 1) if lst else 0.0
        for what in ("discount", "volume") + (("cost",) if key != "revenue" else ()):
            start = disc if what == "discount" else 0.0
            to, got = _reach(lines, what, where, start, key, goal, up, response)
            out["ways"].append({"what": what, "where": where, "from": start, "to": to, "gives": got, "reached": to is not None})
    out["ways"].sort(key=lambda w: not w["reached"])
    return out


def _reach(lines, what, where, start, key, goal, up, response):
    """(setting, result): the setting nearest to today's, in tenths of a percent, that reaches the goal; (None, the best there is) when none does."""
    lo, hi = LEVERS[what]

    def at(tenths):
        v = _reprice(lines, [{"what": what, "to": tenths / 10.0, "where": where}], response)["now"][key]
        return (-math.inf if up else math.inf) if v is None else v

    ok = lambda v: v >= goal if up else v <= goal  # noqa: E731
    if start and ok(at(round(start * 10))):         # the same discount for everyone does it already
        return start, at(round(start * 10))
    best, found = None, []
    for way in (1, -1):         # outwards from today in whole steps, then back in tenths. Not a bisection: with buyers reacting, a discount can help and then hurt
        near = round(start * 10)
        step = 10 if what == "discount" else 20
        while True:
            x = max(lo * 10, min(hi * 10, near + way * step))
            if x == near:
                break
            v = at(x)
            best = v if best is None or (v > best if up else v < best) else best
            if ok(v):
                fine = next(y for y in range(near + way, x + way, way) if ok(at(y)))
                found.append((abs(fine - start * 10), fine))
                break
            near = x
    if not found:
        return None, best if best is not None and math.isfinite(best) else None
    x = min(found)[1]
    return x / 10.0, at(x)


# ---------------------------------------------------------------- forecast

T80 = {4: 1.53, 5: 1.48, 6: 1.44, 7: 1.41, 8: 1.40, 9: 1.38, 10: 1.37, 11: 1.36, 12: 1.36}       # Student's t, 80% two-sided, by degrees of freedom


def _last3(y, h):
    return [statistics.fmean(y[-3:])] * h


def _same_month(y, h):
    """Last year's month, scaled by how the latest three months compare with the same three a year ago."""
    g = sum(y[-3:]) / sum(y[-15:-12])
    return [y[len(y) - 12 + i] * g for i in range(h)]


def _damped(y, h):
    """A level and a trend that fades, both smoothed."""
    level, trend = y[0], 0.0
    for v in y[1:]:
        old = level
        level = 0.4 * v + 0.6 * (level + 0.8 * trend)
        trend = 0.2 * (level - old) + 0.8 * 0.8 * trend
    out, step, damp = [], 0.0, 0.8
    for _ in range(h):
        step += damp * trend
        damp *= 0.8
        out.append(level + step)
    return out


def _blend(y, h):
    return [(a + b) / 2 for a, b in zip(_same_month(y, h), _last3(y, h))]


METHODS = [("the same month last year, scaled", _same_month), ("the last three months, averaged", _last3), ("a fading trend", _damped),
           ("last year and recent months, averaged", _blend)]
NEED = 15


def forecast(spec, ctx, horizon=3, ratio=1.0):
    """The next months for an amount or a count. Months are compared per day, since February is shorter than March."""
    m = S.METRICS[spec["metric"]]
    if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 6:
        raise S.Bad("a forecast covers one to six months")
    if m.get("den"):
        return {"kind": "none", "why": f"{m['name']} is a ratio. Forecast the amounts behind it instead."}
    try:
        hist = _series(spec, ctx)
    except PermissionError as e:
        return {"kind": "refused", "why": str(e)}
    y = [v / S._eom(S._d(k + "-01")).day for k, v in hist]
    while y and y[0] <= 0:
        y, hist = y[1:], hist[1:]
    if len(y) < NEED + 4 or min(y) <= 0:
        return {"kind": "none", "why": "Too little history to forecast from. It takes 19 months in a row with orders."}
    tests = []
    for name, fn in METHODS:
        miss = [[] for _ in range(horizon)]
        for cut in range(NEED, len(y)):            # stand at each past month and look ahead, using only what was known then
            for i, p in enumerate(fn(y[:cut], min(horizon, len(y) - cut))):
                miss[i].append(math.log(y[cut + i] / p) if p > 0 else 1.0)
        tests.append({"name": name, "fn": fn, "miss": miss, "off": statistics.fmean(abs(e) for e in miss[0])})
    best = min(tests, key=lambda t: t["off"])
    errs = best["miss"][0]
    out, a = [], S._d(hist[-1][0] + "-01")
    widths = []
    for i in range(horizon):
        e = best["miss"][i] if len(best["miss"][i]) >= 5 else errs
        sd = math.sqrt(statistics.fmean(x * x for x in e))
        widths.append(max(sd * T80.get(len(e), 1.35), widths[-1] if widths else 0.0))      # further out is never more certain
    for i, p in enumerate(best["fn"](y, horizon)):
        d = S._add_months(a, i + 1)
        v = p * S._eom(d).day
        n = 0 if m["unit"] == "count" else 2
        out.append({"month": f"{d.year}-{d.month:02d}", "value": round(v, n), "low": round(v * math.exp(-widths[i]), n), "high": round(v * math.exp(widths[i]), n),
                    **({"with": round(v * ratio, n)} if ratio != 1.0 else {})})
    inside = sum(abs(e) <= widths[0] for e in errs)
    return {"kind": "forecast", "name": m["name"], "unit": m["unit"], "history": [[k, round(v, 2)] for k, v in hist], "months": out, "method": best["name"],
            "off": round(100 * best["off"], 1), "tried": [{"name": t["name"], "off": round(100 * t["off"], 1)} for t in sorted(tests, key=lambda t: t["off"])],
            "inside": inside, "tests": len(errs)}
