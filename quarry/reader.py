"""Reads a plain question into a spec, with rules a person can check. No model.

Two things matter more than coverage. A word with several meanings ("revenue", "last quarter") keeps all of them, so the
page can show what each would have said. And a word the reader didn't use is reported, never dropped quietly: an answer to
half a question looks exactly like an answer.
"""
import re

from . import semantic as S

MONTHS = {m: i + 1 for i, names in enumerate(["jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july", "aug august",
                                              "sep sept september", "oct october", "nov november", "dec december"]) for m in names.split()}
NUMBERS = {w: i + 1 for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split())}
MON = "(?:" + "|".join(sorted(MONTHS, key=len, reverse=True)) + ")"
NUM = r"(?:\d{1,3}|" + "|".join(NUMBERS) + ")"

METRIC_WORDS = [  # first match wins, so the specific phrases come first. More than one id: an ambiguous phrase, likeliest reading first
    (r"average order(?: value| size)?|avg order(?: value| size)?|aov|basket size|order size|(?:revenue|sales) per order", ["aov"]),
    (r"(?:revenue|sales) (?:after|net of|less|minus) returns", ["kept"]),
    (r"booked (?:revenue|sales)|bookings|gross (?:revenue|sales)", ["booked"]),
    (r"net (?:revenue|sales)", ["revenue"]),
    (r"gross profit|profits?|earnings", ["profit", "margin"]),
    (r"(?:gross |profit )?margins?(?: percentage| percent)?|profitab\w+", ["margin", "profit"]),
    (r"returns? rates?|rate of returns?", ["return_rate"]),
    (r"(?:units |items )?(?:returned|returns)(?: units| items)?|(?:sent|came|come) back", ["returned", "return_rate"]),
    (r"cancell?ation rates?|cancell?ations?|cancell?ed orders|cancel rate", ["cancel_rate"]),
    (r"(?:average |avg )?line discounts?", ["discount_line"]),
    (r"(?:average |avg )?discount(?:s|ing|ed)?(?: rate)?", ["discount", "discount_line"]),
    (r"orders placed|placed orders", ["placed"]),
    (r"active customers|(?:how many|number of) (?:active )?customers|buyers|customers who (?:bought|ordered)", ["customers"]),
    (r"units(?: sold)?|quantit(?:y|ies)|volumes?", ["units"]),
    (r"completed orders", ["orders"]),
    (r"revenues?|sales|turnover|income|sold|sell", ["revenue", "booked", "kept"]),
    (r"orders|order count", ["orders", "placed"]),
]
DIM_WORDS = {"region": r"regions?|areas?|territor(?:y|ies)", "segment": r"segments?|customer types?", "channel": r"(?:sales )?channels?",
             "category": r"categor(?:y|ies)|product lines?|product groups?", "product": r"products?|items?|skus?", "customer": r"customers?|accounts?|compan(?:y|ies)|clients?",
             "month": r"months?", "quarter": r"quarters?", "week": r"weeks?", "day": r"days?"}
ANY_DIM = "|".join(f"(?P<{{0}}{d}>{rx})" for d, rx in DIM_WORDS.items())
MEMBER_WORDS = {  # other ways to say a member's name
    "region": {"North": "northern", "South": "southern", "East": "eastern", "West": "western"},
    "channel": {"Web": "online|website|web orders|web shop", "Sales rep": "sales reps|reps?|rep orders", "Phone": "phone orders|by phone|telephone"},
    "segment": {"Contractor": "contractors", "Facility": "facilities", "Reseller": "resellers"},
    "category": {"Tools": "tool|power tools", "Fasteners": "fastener", "Electrical": "electrics", "Safety": "safety gear|safety products"},
    "product": {"Cordless Drill 18V": "cordless drills?", "Impact Driver 20V": "impact drivers?", "Circular Saw 7in": "circular saws?|saws?", "Hammer Drill Pro": "hammer drills?",
                "Safety Glasses (12)": "safety glasses|glasses", "Hard Hat Class E": "hard hats?|helmets?", "Hi-Vis Vest (10)": "hi-vis vests?|vests?",
                "Wood Screws 5kg": "wood screws|screws", "Anchor Bolts (50)": "anchor bolts|bolts", "Cable Ties (1000)": "cable ties", "Junction Box IP65": "junction box(?:es)?",
                "LED Work Light": "led work lights?|work lights?|lights?"},
}
FAMILIES = {r"drills?": ("product", ["Cordless Drill 18V", "Hammer Drill Pro"])}
SENSITIVE = [  # asked for by name: let the guard refuse it, rather than answer something else
    (r"e-?mails?(?: address(?:es)?)?", "customers", "email"), (r"(?:tele)?phone numbers?|contact (?:details|numbers?)", "customers", "phone"),
    (r"salar(?:y|ies)|payroll|wages?|what do we pay|how much (?:do|does) .* (?:earn|make)", "employees", "salary"),
    (r"(?:unit |product )?costs?(?: price)?s?", "products", "unit_cost"),
]
FELL = r"los[et]|losing|dropp?(?:ed|ing|s)?|fell|fall(?:en|ing|s)?|declin\w+|decreas\w+|worse|worsened|down|shr[aiu]nk\w*|slipp\w+"
ROSE = r"grew|grow(?:n|ing|s|th)?|r[oi]se[ns]?|rising|gain(?:ed|s|ing)?|increas\w+|improv\w+|up|better"
MOVED = r"chang\w+|mov(?:ed?|ing|es)|dr[oi]ve[ns]?|driving|caus\w+|explain\w*|behind"
STOP = set("""a about across all am amount an and any are as at be been being between by can compare compared could did do does during each every far find for from get give
given had has have here how i in into is it its just last list many me month more most much my number of on or our out over overall per percentage please see she he they
show so sum tell than that the their them then there these this those time to total us was we were what when where which who whole why will with within would year you your
value rate level figure figures result results current currently now happened happen go going went come put break broken down split per only just place places placing buy buys bought make makes made came come""".split())


class Text:
    """The question with everything already understood blanked out, so nothing is read twice."""

    def __init__(self, raw):
        s = raw.lower().replace("’", "'").replace("–", "-").replace("%", " percent ")
        s = re.sub(r"'s\b|s'(?=\s|$)", lambda m: "" if m.group(0).startswith("'") else "s", s)
        self.s = " " + re.sub(r"[^\w\s\-]", " ", re.sub(r"(?<=\d),(?=\d)", "", s)) + " "

    def take(self, rx):
        m = re.search(rf"(?<![\w-])(?:{rx})(?![\w-])", self.s)
        if m:
            self.s = self.s[: m.start()] + " | " + self.s[m.end():]
        return m


def _n(w):
    return NUMBERS.get(w) or int(w)


def _month(name, year, last):
    m, t = MONTHS[name], S._d(last)
    y = int(year) if year else t.year if m <= t.month else t.year - 1
    a = S.dt.date(y, m, 1)
    return a, S._eom(a)


def _abs(a, b):
    return {"from": str(a), "to": str(b)}


def _one_period(t, last):
    """The next period named in the text, as a list of readings, likeliest first."""
    m = t.take(rf"(?:between |from )?({MON})(?: (20\d\d))?\s*(?:to|through|until|till|and|-)\s*({MON})(?: (20\d\d))?")
    if m:
        b = _month(m.group(3), m.group(4), last)
        a = _month(m.group(1), m.group(2) or m.group(4), last)
        if a[0] > b[0]:
            a = _month(m.group(1), str(b[0].year - 1), last)
        return [_abs(a[0], b[1])], (_abs(*a), _abs(*b))
    m = t.take(rf"since ({MON})(?: (20\d\d))?")
    if m:
        return [_abs(_month(m.group(1), m.group(2), last)[0], S._d(last))], None
    m = t.take(rf"({MON})(?: (20\d\d))?")
    if m:
        return [_abs(*_month(m.group(1), m.group(2), last))], None
    m = t.take(r"q([1-4])(?: (20\d\d))?|(first|second|third|fourth) quarter(?: (?:of )?(20\d\d))?")
    if m:
        q = int(m.group(1)) if m.group(1) else ["first", "second", "third", "fourth"].index(m.group(3)) + 1
        now, y = S._d(last), m.group(2) or m.group(4)
        y = int(y) if y else now.year if 3 * q - 2 <= now.month else now.year - 1
        a = S.dt.date(y, 3 * q - 2, 1)
        return [_abs(a, S._eom(S._add_months(a, 2)))], None
    m = t.take(rf"(?:last|past|previous|trailing|recent)\s+({NUM})\s+(day|week|month|quarter|year)s?")
    if m:
        n, u = max(1, _n(m.group(1))), m.group(2) + "s"
        n = min(n, S.RELS[u])
        return [{"rel": u, "n": n}] + ([{"rel": "days", "n": 30 * n}] if u == "months" and 30 * n <= S.RELS["days"] else []), None
    m = t.take(r"(?:last|previous|past|prior)\s+(week|month|quarter|year)")
    if m:
        return {"week": [{"rel": "weeks", "n": 1}, {"rel": "days", "n": 7}], "month": [{"rel": "months", "n": 1}, {"rel": "days", "n": 30}],
                "quarter": [{"rel": "quarters", "n": 1}, {"rel": "months", "n": 3}, {"rel": "qtd"}],
                "year": [{"rel": "years", "n": 1}, {"rel": "months", "n": 12}]}[m.group(1)], None
    m = t.take(r"(?:so far )?(?:this|current) (month|quarter|year)(?: so far| to date)?|(year|quarter|month) to date|(ytd|qtd|mtd)")
    if m:
        u = m.group(1) or m.group(2) or {"ytd": "year", "qtd": "quarter", "mtd": "month"}[m.group(3)]
        return [{"rel": {"month": "mtd", "quarter": "qtd", "year": "ytd"}[u]}], None
    m = t.take(r"(20\d\d)")
    if m:
        a = S.dt.date(int(m.group(1)), 1, 1)
        return [_abs(a, min(S.dt.date(a.year, 12, 31), max(a, S._d(last))))], None
    return None


def _dims(t, by):
    named = lambda m, pre: next(d for d in DIM_WORDS if m.group(pre + d))  # noqa: E731
    m = t.take(r"(?:by|per|for each|for every|in each|each|across|split by|broken down by|grouped by)\s+(?:the )?(?:" + ANY_DIM.format("a") + r")(?:\s+(?:(?:and|by|per)\s+)?(?:" + ANY_DIM.format("b") + "))?")
    while m:
        by.append(named(m, "a"))
        if any(m.group("b" + d) for d in DIM_WORDS):
            by.append(named(m, "b"))
        m = t.take(r"(?:by|per|across|split by)\s+(?:the )?(?:" + ANY_DIM.format("a") + ")")
    for rx, d in ((r"monthly|month by month|over time|trends?|trending|by month", "month"), (r"weekly", "week"), (r"daily", "day"), (r"quarterly", "quarter")):
        if t.take(rx):
            by.append(d)


def read(question, ctx):
    """{kind: "spec", spec, readings: {metric: [...], period: [...]}, unused, assumed, lens} or a refusal, a request for
    one more detail, or "unknown"."""
    f = S.facts(ctx)
    t, last = Text(question), f["last"]
    for rx, table, col in SENSITIVE:
        if re.search(rf"(?<![\w-])(?:{rx})(?![\w-])", t.s):
            r = ctx.run(f"SELECT {col} FROM {table} LIMIT 1")
            if not r["ok"]:
                return {"kind": "refused", "why": S.why_refused(r), "sql": f"SELECT {col} FROM {table}"}
    spec, slots, assumed, lens = {"by": [], "where": {}, "not": {}}, {}, [], None

    while t.take(r"forecasts?|predict\w*|expect\w*|outlook|next (?:month|quarter|year|three months|3 months)"):
        lens = "forecast"
    why = bool(t.take("why|what (?:drove|caused|explains)|reasons?(?: for)?"))
    year_on = bool(t.take(r"year over year|year on year|yoy|(?:vs|versus|against|compared (?:to|with)|than|over|on) (?:the )?(?:same (?:period|month|quarter|time) )?(?:last year|a year (?:ago|earlier|before)|the year before|prior year|previous year)"))
    prev_on = bool(t.take(r"month over month|month on month|mom|(?:vs|versus|against|compared (?:to|with)|than|over|on) (?:the )?(?:last|previous|prior) (?:month|quarter|week|period)|(?:vs|versus|against|compared (?:to|with)|than) the (?:month|quarter|week|period) before"))

    known = S.members(ctx)
    # members, longest names first; "without X" and "except X" leave them out
    names = [(dim, m, "|".join([re.sub(r"[^\w\s\-]", " ", m.lower()).strip(), *filter(None, [MEMBER_WORDS.get(dim, {}).get(m)])]))
             for dim in S.FILTERS for m in known[dim]]
    names += [(dim, ms, rx) for rx, (dim, ms) in FAMILIES.items()]
    for dim, member, rx in sorted(names, key=lambda x: -max(map(len, x[2].split("|")))):
        rx = re.sub(r"\s+", r"\\s+", rx)
        m = t.take(rf"(?:excluding|except(?: for)?|without|other than|not including|not|minus)\s+(?:the )?(?:{rx})")
        if m:
            spec["not"].setdefault(dim, []).extend(member if isinstance(member, list) else [member])
        elif t.take(rf"(?:in |for |from |at |of )?(?:the )?(?:{rx})(?: region| segment| channel| category)?"):
            spec["where"].setdefault(dim, []).extend(member if isinstance(member, list) else [member])

    first = _one_period(t, last)
    linked = bool(t.take("vs|versus|against|compared (?:to|with)"))
    second = _one_period(t, last) if first and linked else None
    metric = None
    for rx, ids in METRIC_WORDS:
        if t.take(rx):
            metric = ids
            break
    fell, rose, moved = bool(t.take(FELL)), bool(t.take(ROSE)), bool(t.take(MOVED))
    while t.take(f"{FELL}|{ROSE}|{MOVED}"):
        pass

    m = t.take(rf"(?P<how>top|best|biggest|largest|highest|bottom|worst|lowest|smallest)\s+(?P<n>{NUM})?\s*(?:performing |selling )?(?:" + ANY_DIM.format("a") + ")")
    if m:
        spec["by"].append(next(d for d in DIM_WORDS if m.group("a" + d)))
        if m.group("n"):
            spec["top"] = max(1, min(100, _n(m.group("n"))))
        if m.group("how") in ("bottom", "worst", "lowest", "smallest"):
            spec["sort"] = "low"
    _dims(t, spec["by"])
    while True:
        m = t.take(r"(?:which|what)\s+(?:" + ANY_DIM.format("a") + ")")
        if not m:
            break
        spec["by"].append(next(d for d in DIM_WORDS if m.group("a" + d)))
    if metric is None and "customer" not in spec["by"] and t.take("customers"):
        metric = ["customers"]
    m = t.take(r"(?:highest|largest|biggest|best|most)|(lowest|smallest|worst|least)")
    if m and m.group(1):
        spec["sort"] = "low"

    vague = False
    while t.take(r"how (?:are|is|did|were|was)|doing|performing|performance|health|results?"):
        vague = True
    unused = [w for w in re.findall(r"[a-z][\w\-]+|\d+", t.s) if w not in STOP]
    if metric is None and not spec["by"]:
        if vague and not unused:
            return {"kind": "clarify", "where": spec["where"], "not": spec["not"], "period": (first or ([{"rel": "months", "n": 1}],))[0][0]}
        return {"kind": "unknown", "unused": unused}
    if metric is None:
        metric = ["revenue", "orders", "profit"]
        assumed.append("metric")

    spec["by"] = list(dict.fromkeys(spec["by"]))[:2]
    if sum(bool(S.DIMS[d].get("time")) for d in spec["by"]) > 1:
        spec["by"] = spec["by"][:1]
    changing = fell or rose or moved or why
    if first and first[1] and changing:                       # "from September to October" with a verb: a change between two periods
        periods, spec["compare"] = [first[1][1]], first[1][0]
    elif first:
        periods = first[0]
    else:
        periods = [{"rel": "months", "n": 1}, {"rel": "quarters", "n": 1}] if changing or prev_on else [{"rel": "ytd"}, {"rel": "months", "n": 1}, {"rel": "months", "n": 12}]
        assumed.append("period")
    if second:
        spec["compare"] = second[0][0]
    elif "compare" not in spec and year_on:
        spec["compare"] = "year"
    elif "compare" not in spec and (prev_on or changing):
        spec["compare"] = "previous"
    if changing and spec["by"] and "sort" not in spec and not S.DIMS[spec["by"][0]].get("time"):
        spec["sort"] = "best" if rose and not fell else "worst"
    slots["metric"], slots["period"] = metric, periods
    spec.update(metric=metric[0], period=periods[0])
    return {"kind": "spec", "spec": S.check(spec, ctx), "readings": slots, "unused": unused, "assumed": assumed,
            "lens": lens or ("why" if why else None)}


SAME_THING = [{"revenue", "booked", "kept"}, {"orders", "placed"}, {"discount", "discount_line"}]


def readings(spec, slots, ctx):
    """The answer each other meaning would have given, next to the one that was used."""
    base = dict(spec, by=[])
    for k in ("sort", "top", "compare"):
        base.pop(k, None)
    out, seen, last = [], set(), S.facts(ctx)["last"]

    def total(sp):
        r = ctx.run(S.compile_sql(sp, S.resolve(sp["period"], last), ctx))
        return (r["rows"][0][-1], None) if r["ok"] else (None, S.why_refused(r))
    now, _ = total(base)
    unit = S.METRICS[spec["metric"]]["unit"]
    for slot, options in slots.items():
        for o in options:
            sp = dict(base, **{slot: o})
            rng = S.resolve(sp["period"], last)
            k = (sp["metric"], rng)
            if o != spec[slot] and k in seen or o != spec[slot] and k == (spec["metric"], S.resolve(spec["period"], last)):
                continue
            seen.add(k)
            used = S.resolve(spec["period"], last)
            both = (min(rng[1], used[1]) - max(rng[0], used[0])).days + 1
            if slot == "period" and o != spec[slot] and both / ((max(rng[1], used[1]) - min(rng[0], used[0])).days + 1) > 0.95:
                continue                                      # the same days but one or two: not another meaning
            v, refused = total(sp)
            m = S.METRICS[sp["metric"]]
            row = {"slot": slot, "pick": o, "used": o == spec[slot], "name": m["name"] if slot == "metric" else S.period_name(rng),
                   "says": m["says"] if slot == "metric" else None, "value": v, "unit": m["unit"], "refused": refused}
            days = lambda r: (r[1] - r[0]).days + 1  # noqa: E731
            alike = any({sp["metric"], spec["metric"]} <= g for g in SAME_THING) if slot == "metric" else 0.7 < days(rng) / days(S.resolve(spec["period"], last)) < 1.4
            row["change"] = S.change(unit, v, now) if alike and not row["used"] else None      # a month against a year isn't a difference worth a number
            out.append(row)
    return [r for r in out if sum(x["slot"] == r["slot"] for x in out) > 1]


def alternatives(spec):
    """The meanings to offer for a spec that didn't come from a question, such as one opened from a link."""
    same = next((g for g in SAME_THING if spec["metric"] in g), set())
    return {"metric": [spec["metric"]] + [m for m in S.METRICS if m in same and m != spec["metric"]], "period": [spec["period"]]}


def open_spec(spec, ctx, slots=None):
    """Runs a spec that arrived as data: a link, a saved analysis, an API call, or a changed part of a question."""
    spec = S.check(spec, ctx)
    a = S.run(spec, ctx)
    metric = [m for m in (slots or {}).get("metric", []) if isinstance(m, str) and m in S.METRICS]
    period = [S._period(p) for p in (slots or {}).get("period", [])][:5]
    base = alternatives(spec)
    a["slots"] = {"metric": metric if spec["metric"] in metric else base["metric"], "period": period if spec["period"] in period else base["period"]}
    a["readings"] = readings(spec, a["slots"], ctx) if a["kind"] == "answer" else []
    return dict(a, question=None, unused=[], assumed=[], lens=None)


def clarify(r, ctx):
    """A question too vague to answer gets the three figures it most likely means, already worked out."""
    out = []
    for metric in ("revenue", "margin", "return_rate", "aov"):
        sp = S.check({"metric": metric, "where": r["where"], "not": r["not"], "period": r["period"], "compare": "previous"}, ctx)
        a = S.run(sp, ctx)
        if a["kind"] == "answer":
            out.append({"spec": sp, "name": S.METRICS[metric]["name"], "value": a["total"], "unit": a["unit"], "change": a["change"], "up": S.METRICS[metric].get("up")})
    return out[:3]


def ask(question, ctx):
    """A question in, a page out."""
    r = read(question, ctx)
    if r["kind"] == "clarify":
        return {"kind": "clarify", "question": question, "options": clarify(r, ctx)}
    if r["kind"] != "spec":
        return dict(r, question=question)
    a = S.run(r["spec"], ctx)
    a.update(question=question, unused=r["unused"], assumed=r["assumed"], lens=r["lens"])
    a["readings"] = readings(r["spec"], r["readings"], ctx) if a["kind"] == "answer" else []
    a["slots"] = r["readings"]
    return a
