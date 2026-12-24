/* The page: who is asking, which sheet is open, and the Ask sheet. Numbers and words about them come from quarry/web.py. */
(function () {
  "use strict";
  const D = window.QUARRY, B = D.book, $ = (s, el) => (el || document).querySelector(s);
  const KEY = "quarry.v3", FIRST = "Which region lost margin last month?";
  const fresh = () => ({ me: "marco", load: 0, layer: null, changes: [], classes: { "orders.coupon_code": "quarantined", "customers.tax_id": "quarantined" }, board: JSON.parse(JSON.stringify(B.board)), log: [], work: {} });
  let S = fresh();
  try { const old = JSON.parse(localStorage.getItem(KEY)); if (old && old.board && D.people.some((p) => p.id === old.me)) S = Object.assign(fresh(), old); } catch (e) { /* a blocked or broken store: start fresh */ }
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) { /* private window */ } };

  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
  const person = (id) => D.people.find((p) => p.id === id) || { name: id };
  const me = () => person(S.me), can = (p) => me().can.includes(p);
  const METRIC = Object.fromEntries(B.metrics.map((m) => [m.id, m])), DIM = Object.fromEntries(B.dims.map((d) => [d.id, d]));
  const MONTHS = "January February March April May June July August September October November December".split(" ");

  /* ---------- numbers and dates, written the way semantic.py writes them */
  function num(v, unit) {
    if (v == null) return "";
    const n = (d) => Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }), sign = v < 0 ? "-" : "";
    if (unit === "pct") return sign + n(1) + "%";
    if (unit === "ratio") return sign + n(2);
    const whole = unit === "count" || Math.abs(v) >= 1000;
    return sign + (unit === "money" ? "$" : "") + n(whole ? 0 : 2);
  }
  function delta(c, unit) {
    if (c == null) return "";
    return (c > 0 ? "+" : c < 0 ? "-" : "") + Math.abs(c).toFixed(1) + (unit === "pct" || unit === "points" ? " pts" : "%");
  }
  const adverse = (c, metric) => c && (c > 0) === ((METRIC[metric] || {}).up === "bad");
  function when(v, dim) {
    const m = /^(\d{4})-(\d\d)(?:-(\d\d))?$/.exec(v);
    if (!m) return String(v);
    const mon = MONTHS[+m[2] - 1].slice(0, 3);
    return m[3] ? +m[3] + " " + mon + " " + m[1] : mon + " " + m[1];
  }

  /* ---------- asking the engine */
  function ctx(extra) {
    const c = { role: me().data };
    if (S.load) { c.load = B.loads[S.load - 1].id; c.classes = S.classes; }
    if (S.layer) c.layer = S.layer;
    return Object.assign(c, extra);
  }
  const call = (op, args, extra) => Engine.call(op, Object.assign({ ctx: ctx(extra) }, args)).then((out) => {
    if (out.work) { S.work[S.me] = (S.work[S.me] || 0) + out.work; save(); }
    return out;
  });
  Engine.on((s) => { $("#engine").textContent = s === "ready" ? "" : s === "failed" ? "The engine didn't load" : s; });

  /* ---------- small shared pieces */
  let undo = null, toastTimer = 0;
  function clearToast() { clearTimeout(toastTimer); $("#toast").innerHTML = ""; undo = null; }
  function toast(text, back) {
    undo = back || null;
    $("#toast").innerHTML = "<span>" + esc(text) + "</span>" + (back ? '<button data-do="undo">Undo</button>' : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(clearToast, back ? 8000 : 4000);
  }
  function log(action, target) { S.log.unshift({ who: S.me, action, target }); S.log.length = Math.min(S.log.length, 50); save(); }
  const waiting = (what) => '<div class="wait"><span>' + esc(what || "Working it out") + "</span><i></i>" + (Engine.state() === "ready" ? "" : '<span class="small">The first live question loads Python into this page. It takes a few seconds.</span>') + "</div>";
  const failed = () => '<div class="fail"><b>This needs the engine, and it didn\'t load.</b><span>It comes from cdn.jsdelivr.net. Check the connection, then try again.</span><button class="btn main" data-do="again">Try again</button></div>';
  const denied = (what, who) => '<div class="fail"><b>' + esc(what) + "</b>" + who.map((id) => '<button class="btn" data-do="be" data-v="' + id + '">Open as ' + esc(person(id).name) + "</button>").join("") + "</div>";
  const pressed = (on) => ' aria-pressed="' + !!on + '"';
  const seg = (label, items, now, act) => '<div class="seg" role="group" aria-label="' + esc(label) + '">' + items.map(([v, t]) => '<button data-do="' + act + '" data-v="' + esc(v) + '"' + pressed(v === now) + ">" + esc(t) + "</button>").join("") + "</div>";
  const link = (spec, more) => "#/ask?" + new URLSearchParams(Object.assign({ s: JSON.stringify(spec) }, more));

  function bars(items, unit, opt) {
    const vals = items.flatMap((x) => [x.v || 0, x.was || 0]), hi = Math.max(0, ...vals) || (Math.min(...vals) < 0 ? 0 : 1), lo = Math.min(0, ...vals), span = hi - lo || 1, at = (v) => 100 * (v - lo) / span;
    return '<div class="bars">' + items.map((x) => {
      const tag = x.do ? "button" : "div", a = at(Math.min(0, x.v || 0)), w = at(Math.max(0, x.v || 0)) - a;
      return "<" + tag + ' class="b' + (x.top ? " hit" : "") + '"' + (x.do ? ' data-do="' + x.do + '" data-v="' + esc(x.id) + '"' : "") + (x.tip ? ' data-tip="' + esc(x.tip) + '"' : "") + "><span>" + esc(x.name) + '</span><span class="t">' +
        (lo < 0 ? '<s style="left:' + at(0) + '%"></s>' : "") + '<i class="' + ((x.v || 0) < 0 ? "neg" : "") + '" style="left:' + a + "%;width:" + Math.max(w, 0.3) + '%"></i>' + (x.was != null ? '<u style="left:' + at(x.was) + '%"></u>' : "") + '</span><span class="r">' + esc(x.text || num(x.v, unit)) + "</span></" + tag + ">";
    }).join("") + "</div>" + (opt && opt.key ? '<p class="key"><span><u></u>' + esc(opt.key) + "</span></p>" : "");
  }

  /* ---------- line charts are drawn after the page, at the width they get */
  let plots = [];
  const plot = (o) => '<div class="fig" data-plot="' + (plots.push(o) - 1) + '"></div>';
  function ticks(lo, hi) {
    const raw = (hi - lo) / 4 || 1, p = Math.pow(10, Math.floor(Math.log10(raw))), step = [1, 2, 2.5, 5, 10].map((k) => k * p).find((k) => k >= raw), out = [];
    for (let v = Math.floor(lo / step) * step; v < hi + step * 0.999; v += step) out.push(+v.toFixed(6));
    return out;
  }
  const short = (v, unit) => unit === "pct" ? +v.toFixed(1) + "%" : (unit === "money" ? "$" : "") + (Math.abs(v) >= 1000 ? +(v / 1000).toFixed(1) + "k" : +v.toFixed(1));
  function draw(el) {
    const o = plots[+el.dataset.plot], W = Math.max(180, el.clientWidth), H = o.h || 260, L = o.small ? 36 : 48, R = 12, T = 12, b = 24;
    const pts = o.points, more = o.more || [], all = pts.concat(more), known = all.flatMap((p) => [p.v, p.low, p.high, p.alt]).filter((v) => v != null);
    if (!known.length) { el.textContent = "Nothing to draw."; return; }
    const lo0 = o.max != null ? 0 : Math.min(...known), hi0 = o.max != null ? o.max : Math.max(...known), tk = ticks(o.unit === "pct" && lo0 > 0 && o.max == null ? lo0 : Math.min(0, lo0), hi0), lo = tk[0], hi = tk[tk.length - 1];
    const x = (i) => L + (W - L - R) * (all.length > 1 ? i / (all.length - 1) : 0.5), y = (v) => T + (H - T - b) * (1 - (v - lo) / (hi - lo || 1));
    const path = (list, k, off) => list.reduce((s, p, i) => p[k] == null ? s : s + (s ? "L" : "M") + x(i + off).toFixed(1) + " " + y(p[k]).toFixed(1), "");
    let g = (o.small ? [tk[0], hi] : tk).map((v) => '<line class="g" x1="' + L + '" x2="' + (W - R) + '" y1="' + y(v) + '" y2="' + y(v) + '"/><text x="' + (L - 6) + '" y="' + (y(v) + 4) + '" text-anchor="end">' + short(v, o.unit) + "</text>").join("");
    const every = Math.ceil(all.length / Math.max(2, Math.floor((W - L) / 72)));
    if (o.small) g += '<text x="' + L + '" y="' + (H - 6) + '">' + esc(all[0].name) + '</text><text x="' + (W - R) + '" y="' + (H - 6) + '" text-anchor="end">' + esc(all[all.length - 1].name) + "</text>";
    else all.forEach((p, i) => { if ((all.length - 1 - i) % every === 0) g += '<text x="' + x(i) + '" y="' + (H - 6) + '" text-anchor="' + (i === all.length - 1 ? "end" : "middle") + '">' + esc(p.name) + "</text>"; });
    if (more.length) {
      const from = [Object.assign({}, pts[pts.length - 1], { low: pts[pts.length - 1].v, high: pts[pts.length - 1].v, alt: pts[pts.length - 1].v })].concat(more), off = pts.length - 1;
      g += '<path class="band" d="' + path(from, "high", off) + from.map((p, i) => i).reverse().map((i) => "L" + x(i + off).toFixed(1) + " " + y(from[i].low).toFixed(1)).join("") + 'Z"/><path class="p" d="' + path(from, "v", off) + '"/>';
    }
    g += '<path class="l" d="' + path(pts, "v", 0) + '"/>';
    el.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc(o.label) + '">' + g + '<g class="hover"></g></svg>';
    el.onpointermove = (e) => {
      const r = el.getBoundingClientRect(), i = Math.max(0, Math.min(all.length - 1, Math.round((e.clientX - r.left - L) / (W - L - R) * (all.length - 1)))), p = all[i];
      if (p.v == null) return;
      $(".hover", el).innerHTML = '<line class="cross" x1="' + x(i) + '" x2="' + x(i) + '" y1="' + T + '" y2="' + (H - b) + '"/><circle class="dot" r="5" cx="' + x(i) + '" cy="' + y(p.v) + '"/>';
      tip(p.name + ": " + num(p.v, o.unit) + (p.low != null ? ", likely " + num(p.low, o.unit) + " to " + num(p.high, o.unit) : ""), e.clientX, e.clientY);
    };
    el.onpointerleave = () => { $(".hover", el).innerHTML = ""; tip(); };
  }
  const drawAll = () => document.querySelectorAll("[data-plot]").forEach(draw);
  function tip(text, x, y) {
    const t = $("#tip");
    t.hidden = !text;
    if (!text) return;
    t.textContent = text;
    t.style.left = Math.max(4, Math.min(innerWidth - t.offsetWidth - 4, x + 12)) + "px";
    t.style.top = Math.max(4, y - t.offsetHeight - 10) + "px";
  }

  /* ---------- the Ask sheet */
  const A = { q: null, spec: null, slots: null, a: null, lens: "result", path: null, trail: null, tree: null, by: null, what: null, sc: null, fc: null, cell: null, all: false, seq: 0 };
  const same = (x, y) => Engine.text(x) === Engine.text(y);

  async function ask(p) {
    const n = ++A.seq, q = p.get("q"), s = p.get("s");
    let spec = null;
    if (s) { try { spec = JSON.parse(s); } catch (e) { spec = {}; } }
    const keepSlots = spec && A.slots && A.next === s ? A.slots : null;
    if (!keepSlots) A.slots = null;
    A.next = null;
    if (!spec) A.q = q || FIRST;
    else if (!keepSlots) A.q = null;
    Object.assign(A, { a: null, spec, path: null, trail: null, tree: null, by: null, what: null, sc: null, fc: null, cell: null, all: false, error: false });
    A.lens = p.get("lens") || (p.get("why") ? "why" : "result");
    $("#q").value = A.q || "";
    if (!can("ask")) return;
    const op = spec ? "open" : "ask", args = spec ? Object.assign({ spec }, keepSlots ? { slots: keepSlots } : {}) : { question: A.q };
    if (!Engine.saved(op, Object.assign({ ctx: ctx() }, args))) render();
    try {
      const a = await call(op, args);
      if (n !== A.seq) return;
      A.a = a; A.spec = a.spec || null; A.slots = a.slots || null;
      if (a.lens === "why" && !p.get("lens")) A.lens = "why";
      if (a.lens === "forecast" && !p.get("lens")) A.lens = "forecast";
      if (a.kind === "answer" && a.spec.compare) A.trail = await call("trail", { spec: a.spec });
      if (n !== A.seq) return;
      await lens(A.lens);
    } catch (e) { if (n === A.seq) A.error = true; }
    if (n === A.seq) render();
  }

  async function lens(name) {
    A.lens = name;
    if (!A.a || A.a.kind !== "answer") return;
    if (name === "why" && !A.tree) {
      if (!A.trail) A.trail = await call("trail", { spec: A.spec });
      A.path = A.path || [];
      A.tree = await call("tree", { spec: A.spec, path: A.path });
    }
    if (name === "whatif" && !A.sc) {
      A.what = A.what || firstWhat();
      A.sc = await call("scenario", { spec: A.spec, levers: A.what.levers, response: A.what.response });
    }
    if (name === "forecast" && !A.fc) A.fc = await call("forecast", { spec: A.spec });
  }
  /* Start from the cause when there is one: what if South's discount on Tools had stayed where it was? */
  function firstWhat() {
    const where = {}, t = A.trail;
    ["region", "category", "channel", "segment", "product"].forEach((d) => { if (A.spec.where[d]) where[d] = A.spec.where[d]; });
    let to = 10;
    if (t && t.cause && t.cause.is === "Discount given") { t.steps.forEach((s) => { where[s.dim] = [s.is]; }); to = Math.round(t.cause.was); }
    return { levers: [{ what: "discount", to, where }], response: 0 };
  }

  function go(spec, keep) {
    spec = JSON.parse(JSON.stringify(spec));
    const timed = spec.by.some((d) => DIM[d].time);
    if (!spec.compare) { delete spec.compare; if (spec.sort === "worst" || spec.sort === "best") delete spec.sort; }
    if (!spec.by.length || timed) { delete spec.sort; delete spec.top; }
    const s = JSON.stringify(spec), h = "#/ask?" + new URLSearchParams(A.lens === "result" ? { s } : { s, lens: A.lens });
    A.next = keep ? s : null;
    if (location.hash === h) route(); else location.hash = h;
  }

  function said(a) {
    return '<h1 class="said">' + a.sentence.map((p) => p.slot ? '<button class="tok" data-do="tok" data-v="' + p.slot + '" aria-haspopup="menu">' + esc(p.t) + "</button>" : esc(p.t)).join("") + "</h1>";
  }
  function adds(a) {
    const s = a.spec, out = [];
    if (s.by.length < 2) out.push(["add.by", s.by.length ? "Split again" : "Split"]);
    out.push(["add.where", "Narrow"]);
    if (!s.compare) out.push(["add.compare", "Compare"]);
    return '<div class="add">' + out.map(([v, t]) => '<button class="lnk small" data-do="tok" data-v="' + v + '" aria-haspopup="menu">' + t + "</button>").join("") + "</div>";
  }

  const LENS = [["result", "Result"], ["why", "Why"], ["whatif", "What if"], ["forecast", "Forecast"], ["sql", "SQL"]];
  function askView() {
    if (!can("ask")) return "<h1>" + esc(A.q || "Ask") + '</h1><div class="sec">' + denied("Admins run the service and can't query data.", ["marco", "dana"]) + "</div>";
    if (A.error) return "<h1>" + esc(A.q || "Your analysis") + '</h1><div class="sec">' + failed() + "</div>";
    const a = A.a;
    if (!a) return "<h1>" + esc(A.q || "Your analysis") + "</h1>" + waiting();
    if (a.kind === "answer") return '<div class="cols"><article>' + answer(a) + "</article>" + side(a) + "</div>";
    let body;
    if (a.kind === "refused") {
      body = '<p class="answer">Not available to ' + esc(me().name) + '.</p><p class="note soft">The query ' + esc(a.why) + ".</p>" + (/unit_cost/.test(a.why) ? '<p class="row" style="margin-top:16px"><button class="btn" data-do="be" data-v="marco">Open as Marco Bell</button></p>' : "");
    } else if (a.kind === "clarify") {
      body = '<p class="answer">Which figure do you mean?</p><div style="max-width:560px;margin-top:16px">' + a.options.map((o) => '<button class="pick" data-do="spec" data-v="' + esc(JSON.stringify(o.spec)) + '"><i></i><span>' + esc(o.name) + "</span><b>" + num(o.value, o.unit) + '</b><small class="' + (adverse(o.change, o.spec.metric) ? "bad" : "") + '">' + delta(o.change, o.unit) + " on the month before</small></button>").join("") + "</div>";
    } else {
      body = '<p class="answer">' + (a.kind === "invalid" ? "This link doesn't match anything in the warehouse." : "No metric matches that question.") + '</p><p class="note soft">' + (a.kind === "invalid" ? esc(a.why) + "." : "Try naming a figure, such as revenue, margin, orders, returns or discount.") + "</p>";
    }
    return '<div class="cols"><article><h1>' + esc(A.q || "Your analysis") + "</h1>" + body + "</article>" + side(a) + "</div>";
  }

  function answer(a) {
    const saved = S.board.find((b) => same(b.spec, a.spec) && (b.owner === S.me || b.shared));
    let h = said(a) + adds(a);
    if (a.unused && a.unused.length) h += '<p class="note"><b>Not used:</b> ' + esc(a.unused.join(", ")) + "." + (a.draft && a.draft.ok ? ' <button class="lnk" data-do="lens" data-v="sql">A sample query covers it</button>' : "") + "</p>";
    h += '<p class="answer"><b>' + (a.empty ? "" : num(a.total, a.unit)) + "</b>" + esc(a.summary) + "</p>";
    if (A.trail && A.trail.kind === "tree" && A.trail.steps && A.trail.steps.length && A.lens === "result") h += '<p class="note">' + esc(A.trail.text) + ' <button class="lnk" data-do="lens" data-v="why">See why</button></p>';
    if (a.scope) h += '<p class="note soft">' + esc(a.scope) + " only. " + esc(me().name) + " reads one region.</p>";
    h += '<div class="lens">' + seg("View", LENS, A.lens, "lens") + '<div class="row">' + (saved ? '<a class="btn" href="#/board">On the board</a>' : '<button class="btn" data-do="keep">Save to board</button>') + '<button class="btn" data-do="share">Copy link</button><button class="btn" data-do="csv">CSV</button></div></div>';
    return h + ({ result, why, whatif, forecast, sql }[A.lens] || result)(a);
  }

  const heads = (a) => a.columns.map((c, i) => i < a.spec.by.length ? c[0].toUpperCase() + c.slice(1) : c === "previous" ? a.previous[2] : c === "change" ? "Change" : a.previous ? a.period[2] : METRIC[c].name);
  const cellText = (a, row, i) => i < a.spec.by.length ? when(row[i]) : a.columns[i] === "change" ? delta(row[i], a.unit) : num(row[i], a.unit);

  function result(a) {
    if (a.empty) return "";
    const n = a.spec.by.length, rows = a.rows;
    let h = "";
    if (a.chart === "line") h += plot({ points: rows.map((r) => ({ name: when(r[0]), v: r[1] })), unit: a.unit, label: heads(a)[1] + " by " + a.columns[0] });
    else if (a.chart === "lines") {
      const names = [...new Set(rows.map((r) => r[1]))].slice(0, 12), times = [...new Set(rows.map((r) => r[0]))], max = Math.max(...rows.map((r) => r[2] || 0)), get = new Map(rows.map((r) => [r[0] + "|" + r[1], r[2]]));
      h += '<div class="multi">' + names.map((nm) => "<div><h3>" + esc(nm) + "</h3>" + plot({ small: 1, h: 120, max, points: times.map((t) => ({ name: when(t), v: get.has(t + "|" + nm) ? get.get(t + "|" + nm) : null })), unit: a.unit, label: nm }) + "</div>").join("") + "</div>";
    } else if (a.chart === "bar") {
      const hasPrev = !!a.previous;
      h += bars(rows.map((r, i) => ({ name: r[0], v: r[n], was: hasPrev ? r[n + 1] : null, top: i === 0 && rows.length > 1, tip: hasPrev ? r[0] + ": " + num(r[n], a.unit) + ", was " + num(r[n + 1], a.unit) : null })), a.unit, hasPrev ? { key: a.previous[2] } : null);
    }
    return h + grid(a);
  }

  function grid(a) {
    const cols = heads(a), n = a.spec.by.length, shown = A.all ? a.rows : a.rows.slice(0, 30), L = (i) => String.fromCharCode(65 + i), at = A.cell || [0, Math.min(n, cols.length - 1)];
    let h = '<div class="scroll" tabindex="-1"><table class="sheet" aria-label="Rows"><thead><tr class="abc"><th class="n"></th>' + cols.map((c, i) => '<th scope="col" class="' + (at[1] === i ? "on" : "") + '">' + L(i) + '</th>').join("") + '</tr></thead><tbody><tr class="names"><th class="n">1</th>' + cols.map((c, i) => '<td class="' + (i >= n ? "r" : "") + '" tabindex="-1">' + esc(c) + "</td>").join("") + "</tr>";
    h += shown.map((r, j) => '<tr><th class="n' + (at[0] === j ? " on" : "") + '">' + (j + 2) + "</th>" + r.map((v, i) => '<td data-cell="' + j + "," + i + '" tabindex="' + (at[0] === j && at[1] === i ? 0 : -1) + '" class="' + (i >= n ? "r" : "") + (a.columns[i] === "change" && adverse(v, a.spec.metric) ? " bad" : "") + '">' + esc(cellText(a, r, i)) + "</td>").join("") + "</tr>").join("");
    h += '</tbody></table></div><div class="ref" id="ref">' + ref(a, at) + "</div>";
    if (a.of > a.rows.length) h += '<p class="small soft">' + a.rows.length + " of " + a.of + " shown.</p>";
    if (a.rows.length > shown.length) h += '<button class="lnk" data-do="all">Show all ' + a.rows.length + " rows</button>";
    return h;
  }
  function ref(a, [j, i]) {
    const r = a.rows[j], n = a.spec.by.length;
    if (!r) return "";
    const name = r.slice(0, n).map((v) => when(v)).join(", "), m = METRIC[a.spec.metric];
    let t = "<b>" + String.fromCharCode(65 + i) + (j + 2) + "</b>";
    if (i < n) t += "<span>" + esc(when(r[i])) + "</span>" + (B.members[a.columns[i]] && !a.spec.where[a.columns[i]] ? '<button class="lnk" data-do="only" data-d="' + a.columns[i] + '" data-v="' + esc(r[i]) + '">Only ' + esc(r[i]) + "</button>" : "");
    else if (a.columns[i] === "change") t += "<span>" + esc(name + ": " + a.period[2] + " against " + a.previous[2]) + "</span>";
    else t += "<span>" + esc((name ? name + ", " : "") + (a.columns[i] === "previous" ? a.previous[2] : a.period[2]) + ". " + m.says) + ".</span>";
    return t;
  }

  function why(a) {
    const t = A.tree, tr = A.trail;
    if (!t) return waiting();
    if (t.kind === "refused") return '<p class="lead">The query ' + esc(t.why) + ".</p>";
    if (t.kind !== "tree") return '<p class="lead">One of the two periods has no orders, so there is no change to explain.</p>';
    const steps = tr && tr.steps || [], path = A.path;
    let h = tr && tr.text ? '<p class="lead">' + esc(tr.text) + (tr.noise ? " " + (tr.noise.unusual ? "A usual month moves " : "That is ordinary: a usual month moves ") + Math.abs(tr.noise.usual).toFixed(1) + (tr.noise.unit === "points" ? " points" : "%") + "." : "") + "</p>" : "";
    const crumbs = path.length ? path : steps;
    h += '<nav class="crumb" aria-label="Where you are"><button class="lnk" data-do="path" data-v="0"' + (path.length ? "" : " aria-current=true") + ">Everything</button>" + crumbs.map((p, i) => '<span aria-hidden="true">/</span><button class="lnk" data-do="path" data-v="' + (i + 1) + '"' + (path.length === i + 1 ? " aria-current=true" : "") + ">" + esc(p.is) + "</button>").join("") + "</nav>";
    h += '<h2>' + num(t.was, t.unit) + " to " + num(t.now, t.unit) + '</h2><p class="soft" style="margin-bottom:16px">' + esc(t.periods[0]) + " to " + esc(t.periods[1]) + (path.length ? ". This part moved the total by " + part(t.at_top, t.unit) : "") + ".</p>";
    if (t.splits.length) {
      const s = t.splits.find((x) => x.dim === A.by) || t.splits[0], down = t.change < 0;
      const top = s.parts.reduce((x, y) => (down ? y.total < x.total : y.total > x.total) ? y : x);
      h += '<div class="row" style="margin-bottom:16px">' + seg("Split by", t.splits.map((x) => [x.dim, x.dim[0].toUpperCase() + x.dim.slice(1)]), s.dim, "splitby") + "</div>";
      h += bars(s.parts.map((p) => ({ id: p.is, name: p.is, v: p.total, top: p === top, text: part(p.total, t.unit), do: path.length < 3 ? "drill" : null, tip: p.is + ": " + num(p.was, t.unit) + " to " + num(p.now, t.unit) + (p.shift ? ". Own movement " + part(p.own, t.unit) + ", weight " + part(p.shift, t.unit) : "") })), t.unit);
    }
    if (t.factors.length) h += '<h3 style="margin-bottom:8px">What it is made of</h3><div class="scroll"><table class="plain stack" style="max-width:720px"><thead><tr><th>Part</th><th class="r">Before</th><th class="r">After</th><th class="r">Moved the total by</th></tr></thead><tbody>' + t.factors.map((f) => "<tr><td>" + esc(f.is) + '</td><td class="r">' + num(f.was, f.unit) + '</td><td class="r">' + num(f.now, f.unit) + '</td><td class="r">' + part(f.total, t.unit) + "</td></tr>").join("") + "</tbody></table></div>";
    return h;
  }
  const part = (v, unit) => (v > 0 ? "+" : v < 0 ? "-" : "") + (unit === "pct" ? Math.abs(v).toFixed(2) + " pts" : num(Math.abs(v), unit));

  function whatif() {
    const w = A.what || firstWhat(), r = A.sc;
    const opts = (list, now) => list.map(([v, t]) => '<option value="' + esc(v) + '"' + (String(v) === String(now) ? " selected" : "") + ">" + esc(t) + "</option>").join("");
    const pick = (i, d, all, lv) => '<label class="f">' + d[0].toUpperCase() + d.slice(1) + '<select data-lever="' + i + '" data-k="' + d + '">' + opts([["", all]].concat(B.members[d].map((m) => [m, m])), (lv.where[d] || [""])[0]) + "</select></label>";
    let h = w.levers.map((lv, i) => '<div class="form"><label class="f">Change<select data-lever="' + i + '" data-k="what">' + opts([["discount", "Discount, to"], ["volume", "Units sold, by"]].concat(!r || r.sees_cost !== false ? [["cost", "Unit cost, by"]] : []), lv.what) + '</select></label><label class="f">Percent<input type="number" data-lever="' + i + '" data-k="to" value="' + lv.to + '" min="' + (lv.what === "discount" ? 0 : -90) + '" max="' + (lv.what === "discount" ? 90 : 300) + '" step="1" style="width:88px"></label>' +
      pick(i, "region", "Every region", lv) + pick(i, "category", "Every category", lv) + pick(i, "channel", "Every channel", lv) + (i ? '<button class="lnk" data-do="unlever" data-v="' + i + '">Remove</button>' : "") + "</div>").join("");
    h += '<div class="form"><label class="f">Buyers react to price<select data-k="response">' + opts([[0, "Not at all"], [0.8, "A little"], [1.5, "Clearly"], [2.5, "Strongly"]], w.response) + "</select></label>" + (w.levers.length < 3 ? '<button class="btn" data-do="lever">Add a change</button>' : "") + "</div>";
    if (!r) return h + waiting();
    if (r.kind === "invalid") return h + '<p class="bad" role="alert">' + esc(r.why[0].toUpperCase() + r.why.slice(1)) + ".</p>";
    if (r.kind !== "scenario") return h + '<p class="lead">' + (r.why ? "The query " + esc(r.why) : "No orders match") + ".</p>";
    const L = [["revenue", "Net revenue", "money"], ["profit", "Gross profit", "money"], ["margin", "Gross margin", "pct"], ["discount", "Average discount", "pct"], ["units", "Units sold", "count"]].filter(([k]) => r.now[k] != null);
    h += '<div class="scroll"><table class="plain" style="max-width:720px"><thead><tr><th>' + esc(r.period) + '</th><th class="r">As it was</th><th class="r">What if</th><th class="r">Difference</th></tr></thead><tbody>' + L.map(([k, t, u]) => "<tr><td>" + t + '</td><td class="r">' + num(r.was[k], u) + '</td><td class="r"><b>' + num(r.now[k], u) + '</b></td><td class="r">' + part(u === "pct" ? +(r.now[k] - r.was[k]).toFixed(1) : r.now[k] - r.was[k], u) + "</td></tr>").join("") + "</tbody></table></div>";
    if (r.loses_on_each) h += '<p class="note">At that price every unit loses money, so no volume makes up for it.</p>';
    else if (r.break_even != null && w.levers[0].what === "discount") h += '<p class="note">' + (r.break_even > 0 ? "It would take " + Math.round(r.break_even) + "% more units of what changed to earn the same profit as before." : "Profit would be the same even with " + Math.round(-r.break_even) + "% fewer units of what changed.") + "</p>";
    return h;
  }

  function forecast(a) {
    const f = A.fc;
    if (!f) return waiting();
    if (f.kind !== "forecast") return '<p class="lead">' + esc(f.kind === "refused" ? "The query " + f.why + "." : f.why) + "</p>" + (METRIC[a.spec.metric].unit === "pct" ? '<div class="row">' + ["revenue", "profit"].filter((m) => m !== "profit" || !/margin/.test(a.spec.metric) || me().data === "finance").map((m) => '<button class="btn" data-do="metric" data-v="' + m + '">' + METRIC[m].name + "</button>").join("") + "</div>" : "");
    let h = plot({ points: f.history.map(([k, v]) => ({ name: when(k), v })), more: f.months.map((m) => ({ name: when(m.month), v: m.value, low: m.low, high: m.high })), unit: f.unit, label: f.name + " by month, with a forecast" });
    h += '<div class="scroll"><table class="plain" style="max-width:560px"><thead><tr><th>Month</th><th class="r">' + esc(f.name) + '</th><th class="r">Four times in five</th></tr></thead><tbody>' + f.months.map((m) => "<tr><td>" + when(m.month) + '</td><td class="r"><b>' + num(m.value, f.unit) + '</b></td><td class="r">' + num(m.low, f.unit) + " to " + num(m.high, f.unit) + "</td></tr>").join("") + "</tbody></table></div>";
    return h + '<p class="note soft">Uses ' + esc(f.method) + ". Tested on " + f.tests + " past months, it was off by " + f.off + "% on average, and " + f.inside + " of them fell inside the range.</p>";
  }

  function sql(a) {
    const d = a.draft, q = D.questions.find((x) => A.q && x.ask.toLowerCase() === A.q.toLowerCase()), s = q && q.by_role[me().data];
    let h = '<pre id="sqltext">' + esc(a.sql) + '</pre><div class="row" style="margin:8px 0 0"><a class="btn" href="#/access/sql?' + esc(new URLSearchParams({ sql: a.sql })) + '">Edit in SQL</a><button class="btn" data-do="copysql">Copy</button></div>';
    if (!d) return h;
    h += '<section class="sec"><h2>Sample draft</h2>';
    if (d.check) h += '<p class="note" style="margin-bottom:12px">' + (d.check.agrees ? "Its numbers match the metric." : "<b>It differs" + (d.check.where ? " for " + esc(d.check.where) : "") + ":</b> " + num(d.check.draft, d.check.unit) + " against " + num(d.check.metric, d.check.unit) + (d.check.why ? ", because " + esc(d.check.why) : "") + ".") + "</p>";
    if (s && s.kind === "answer") {
      h += '<p class="note" style="margin-bottom:12px">' + traced(s.answer, s.provenance) + "</p>";
      if (s.draft && s.draft.rejected) h += '<p class="note" style="margin-bottom:12px"><b>Held back:</b> ' + esc(s.draft.text) + " It " + esc(s.draft.rejected) + ".</p>";
      if (a.unused.length) h += '<div class="scroll" style="margin-bottom:12px"><table class="sheet"><tbody><tr class="names">' + s.result.columns.map((c) => "<td>" + esc(c.replace(/_/g, " ")) + "</td>").join("") + "</tr>" + s.result.rows.slice(0, 20).map((r) => "<tr>" + r.map((v) => typeof v === "number" ? '<td class="r">' + v.toLocaleString("en-US") + "</td>" : "<td>" + esc(when(v)) + "</td>").join("") + "</tr>").join("") + "</tbody></table></div>";
    }
    return h + (d.ok ? "" : '<p class="note" style="margin-bottom:12px">The guard refuses it for ' + esc(me().name) + ".</p>") + "<pre>" + esc(d.sql) + "</pre></section>";
  }
  function traced(text, marks) {
    let h = "", at = 0;
    (marks || []).forEach((m) => { h += esc(text.slice(at, m.start)) + '<span class="num" tabindex="0" data-tip="' + esc(m.src || "") + '">' + esc(m.text) + "</span>"; at = m.end; });
    return h + esc(text.slice(at));
  }

  function side(a) {
    let h = '<aside class="side" aria-label="More">';
    const groups = [["metric", "What it could mean"], ["period", "When it could mean"]];
    groups.forEach(([slot, title]) => {
      const rows = (a.readings || []).filter((r) => r.slot === slot);
      if (rows.length < 2) return;
      h += "<section><h2>" + title + '</h2><div role="radiogroup" aria-label="' + title + '">' + rows.map((r) => '<button class="pick" role="radio" aria-checked="' + r.used + '" data-do="read" data-k="' + slot + '" data-v="' + esc(JSON.stringify(r.pick)) + '"><i></i><span>' + esc(r.name) + "</span><b>" + (r.refused ? "hidden" : num(r.value, r.unit) || "none") + "</b>" + (r.says || r.change != null ? "<small>" + esc([r.says, r.change != null ? delta(r.change, r.unit) : ""].filter(Boolean).join(", ")) + "</small>" : "") + "</button>").join("") + "</div></section>";
    });
    const scope = (D.policy.scope || {})[me().data], sig = S.load ? [] : B.signals.filter((x) => (!x.cost || me().data === "finance") && (!scope || x.region === scope));
    if (sig.length) h += '<section><h2>Unusual</h2><ul class="list">' + sig.map((x) => '<li><button data-do="spec" data-l="why" data-v="' + esc(JSON.stringify(x.spec)) + '">' + esc(x.text.replace(" · ", ", ")) + "</button></li>").join("") + "</ul></section>";
    const more = D.questions.filter((q) => q.ask !== A.q && !["Q-16", "Q-10", "Q-11", "Q-15"].includes(q.id)).slice(0, 14);
    h += '<section><h2>Ask next</h2><ul class="list">' + pickSome(more, 6).map((q) => '<li><button data-do="q" data-v="' + esc(q.ask) + '">' + esc(q.ask) + "</button></li>").join("") + "</ul></section>";
    return h + "</aside>";
  }
  const pickSome = (list, n) => ["Q-05", "Q-07", "Q-17", "Q-09", "Q-14", "Q-12", "Q-02", "Q-03"].map((id) => list.find((q) => q.id === id)).filter(Boolean).slice(0, n);

  /* ---------- menus on the marked words */
  let pop = null;
  function open(btn, items, label) {
    close();
    const el = $("#pop"), r = btn.getBoundingClientRect();
    el.innerHTML = items.map((x, i) => x === "-" ? "<hr>" : '<button role="menuitemradio" aria-checked="' + !!x.on + '" data-pop="' + i + '" tabindex="-1"><span>' + esc(x.t) + "</span>" + (x.s ? "<small>" + esc(x.s) + "</small>" : "") + "</button>").join("");
    el.hidden = false;
    el.setAttribute("role", "menu"); el.setAttribute("aria-label", label);
    el.style.left = Math.max(8, Math.min(innerWidth - el.offsetWidth - 8, r.left)) + "px";
    el.style.top = (r.bottom + el.offsetHeight + 8 > innerHeight && r.top > el.offsetHeight + 8 ? r.top - el.offsetHeight - 4 : Math.min(r.bottom + 4, innerHeight - el.offsetHeight - 8)) + "px";
    btn.setAttribute("aria-expanded", "true");
    pop = { btn, items };
    ($("[aria-checked=true]", el) || $("button", el)).focus();
  }
  function close(back) {
    if (!pop) return;
    $("#pop").hidden = true;
    pop.btn.setAttribute("aria-expanded", "false");
    if (back && pop.btn.isConnected) pop.btn.focus();
    pop = null;
  }
  const PERIODS = [["Last month", { rel: "months", n: 1 }], ["Last 3 months", { rel: "months", n: 3 }], ["Last quarter", { rel: "quarters", n: 1 }], ["This year so far", { rel: "ytd" }], ["Last 12 months", { rel: "months", n: 12 }], ["Last year", { rel: "years", n: 1 }]];
  function months(n) {
    const out = [];
    let [y, m] = B.last.split("-").map(Number);
    for (let i = 0; i < n; i++) {
      const p = String(m).padStart(2, "0"), end = new Date(Date.UTC(y, m, 0)).getUTCDate();
      out.push([MONTHS[m - 1] + " " + y, { from: y + "-" + p + "-01", to: y + "-" + p + "-" + end }]);
      if (!--m) { m = 12; y--; }
    }
    return out;
  }
  function tokenMenu(btn, slot) {
    const s = A.spec, set = (ch) => () => go(Object.assign({}, s, ch), true), [kind, dim] = slot.split(".");
    let items = [], label = "Change";
    if (slot === "metric") { label = "Metric"; items = B.metrics.map((m) => ({ t: m.name, on: m.id === s.metric, run: set({ metric: m.id }) })); }
    else if (slot === "by0" || slot === "by1" || slot === "add.by") {
      const i = slot === "add.by" ? s.by.length : +slot[2], other = s.by[1 - i];
      label = "Split by";
      items = B.dims.filter((d) => d.id !== other && !(d.time && other && DIM[other].time)).map((d) => ({ t: d.name, on: s.by[i] === d.id, run: () => { const by = s.by.slice(); by[i] = d.id; go(Object.assign({}, s, { by }), true); } }));
      if (slot !== "add.by") items.push("-", { t: "No split", run: set({ by: s.by.filter((_, j) => j !== i) }) });
    } else if (kind === "where" || kind === "not") {
      label = dim;
      const now = s[kind][dim], put = (vals) => () => { const o = Object.assign({}, s[kind]); if (vals) o[dim] = vals; else delete o[dim]; go(Object.assign({}, s, { [kind]: o }), true); };
      items = (B.members[dim] || now).map((m) => ({ t: m, on: now.includes(m), run: put([m]) }));
      items.push("-", { t: kind === "not" ? "Leave nothing out" : "Every " + dim, run: put(null) });
    } else if (slot === "add.where") {
      label = "Only";
      Object.keys(B.members).forEach((d) => B.members[d].forEach((m) => items.push({ t: m, s: d, on: (s.where[d] || []).includes(m), run: () => go(Object.assign({}, s, { where: Object.assign({}, s.where, { [d]: [m] }) }), true) })));
    } else if (slot === "period") {
      label = "Period";
      const f = ([t, p]) => ({ t, on: same(p, s.period), run: set({ period: p }) });
      items = PERIODS.map(f).concat("-", months(6).map(f));
    } else if (slot === "compare" || slot === "add.compare") {
      label = "Compare with";
      items = [["The period before", "previous"], ["The same period a year earlier", "year"]].map(([t, c]) => ({ t, on: s.compare === c, run: set({ compare: c }) }));
      if (s.compare) items.push("-", { t: "Nothing", run: set({ compare: null }) });
    } else if (slot === "sort") {
      label = "Order";
      items = [["Highest first", "value"], ["Lowest first", "low"]].concat(s.compare ? [["Biggest falls first", "worst"], ["Biggest rises first", "best"]] : []).map(([t, v]) => ({ t, on: (s.sort || "value") === v, run: set({ sort: v }) }));
      items.push("-", ...[3, 5, 10].map((n) => ({ t: "Top " + n, on: s.top === n, run: set({ top: n }) })), { t: "All of them", on: !s.top, run: set({ top: undefined }) });
    }
    open(btn, items, label);
  }

  /* ---------- actions */
  const ACT = {
    undo() { const f = undo; clearToast(); if (f) { f(); save(); route(); } },
    again() { route(); },
    be(b) { S.me = b.dataset.v; clearToast(); save(); route(); },
    q(b) { location.hash = "#/ask?" + new URLSearchParams({ q: b.dataset.v }); },
    spec(b) { A.slots = null; location.hash = link(JSON.parse(b.dataset.v), b.dataset.l ? { lens: b.dataset.l } : {}); },
    tok(b) { tokenMenu(b, b.dataset.v); },
    read(b) { const k = b.dataset.k, v = JSON.parse(b.dataset.v); go(Object.assign({}, A.spec, { [k]: v }), true); },
    only(b) { const s = A.spec, d = b.dataset.d; go(Object.assign({}, s, { by: s.by.filter((x) => x !== d), where: Object.assign({}, s.where, { [d]: [b.dataset.v] }) }), true); },
    metric(b) { go(Object.assign({}, A.spec, { metric: b.dataset.v }), true); },
    all() { A.all = true; render(); },
    async lens(b) { await step(() => lens(b.dataset.v), () => { A.lens = b.dataset.v; }); },
    splitby(b) { A.by = b.dataset.v; render(); },
    path(b) { walk((A.path.length ? A.path : A.trail.steps || []).slice(0, +b.dataset.v)); },
    drill(b) { walk(A.path.concat({ dim: A.by && A.tree.splits.some((s) => s.dim === A.by) ? A.by : A.tree.splits[0].dim, is: b.dataset.v })); },
    lever() { A.what.levers.push({ what: "volume", to: 10, where: {} }); rethink(); },
    unlever(b) { A.what.levers.splice(+b.dataset.v, 1); rethink(); },
    keep() {
      const item = { id: "n" + Date.now(), owner: S.me, shared: false, spec: A.spec, title: A.a.sentence.map((p) => p.t).join(""), cert: null };
      S.board.unshift(item); save(); render();
      toast("Saved to the board", () => { S.board = S.board.filter((x) => x.id !== item.id); });
    },
    share() { copy(location.href.split("#")[0] + link(A.spec, Object.assign({ as: S.me }, A.lens === "result" ? {} : { lens: A.lens })), "Link copied. Whoever opens it sees what their role allows."); },
    copysql() { copy(A.a.sql, "SQL copied"); },
    csv() { const a = A.a; csv(heads(a), a.rows, a.sentence.map((p) => p.t).join("")); }
  };
  function copy(text, ok) { (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(() => toast(ok), () => toast("The browser didn't allow copying")); }
  function csv(head, rows, name) {      // text that a spreadsheet would run as a formula is marked as text, as in the service's exports
    const cell = (v) => { v = v == null ? "" : typeof v === "string" && /^[=+\-@\t\r]/.test(v) ? "'" + v : String(v); return /[",\n\r]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };
    const url = URL.createObjectURL(new Blob([[head].concat(rows).map((r) => r.map(cell).join(",")).join("\r\n") + "\r\n"], { type: "text/csv" })), l = document.createElement("a");
    l.href = url; l.download = name.replace(/[^\w ]/g, "").trim().replace(/ +/g, "-").toLowerCase().slice(0, 60) + ".csv"; l.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  /* Show the waiting state at once, then the result, unless the person has moved on. */
  async function step(work, before) {
    const n = A.seq, v = view.name;
    if (before) before();
    render();
    try { await work(); } catch (e) { if (n === A.seq) A.error = true; }
    if (n === A.seq && v === view.name) render();
  }
  function walk(path) { step(() => call("tree", { spec: A.spec, path }).then((t) => { A.tree = t; A.path = path; A.by = null; })); }
  let think = 0;
  function rethink() {
    const n = ++think, w = A.what;
    step(() => call("scenario", { spec: A.spec, levers: w.levers, response: w.response }).then((r) => { if (n === think) A.sc = r; }));
  }

  /* ---------- the frame */
  const TABS = [["ask", "Ask"], ["board", "Board"], ["metrics", "Metrics"], ["access", "Access"], ["report", "Report"], ["admin", "Admin"]];
  const OLD = { pins: "board", review: "metrics", guard: "access/sql", evals: "admin/checks", governance: "admin/activity" };
  let view = { name: "ask", sub: "", p: new URLSearchParams() }, booted = false;
  const U = { D, B, S: () => S, A, $, esc, num, delta, adverse, when, call, ctx, me, can, person, METRIC, DIM, bars, plot, seg, waiting, failed, denied, link, traced, toast, log, save, render: () => render(), route: () => route(), csv, ACT, view: () => view, part, same,
    reset() { const old = S; S = fresh(); save(); location.hash = "#/ask"; toast("The demo is back to its start", () => { S = old; }); } };
  const SHEET = window.Sheets(U);

  function route() {
    close();
    const [path, query] = location.hash.replace(/^#\/?/, "").split("?"), p = new URLSearchParams(query || "");
    let [name, sub] = (path || "ask").split("/");
    if (OLD[name]) {
      const atk = name === "guard" && p.get("atk");
      [name, sub] = OLD[name].split("/");
      if (atk) p.set("atk", atk);
      return location.replace("#/" + name + (sub ? "/" + sub : "") + (p.toString() ? "?" + p : ""));
    }
    if (!TABS.some((t) => t[0] === name)) name = "ask";
    const as = { finance: "marco", sales: "dana", south: "priya" }[p.get("as")] || p.get("as");
    if (as && D.people.some((x) => x.id === as)) { S.me = as; p.delete("as"); save(); history.replaceState(null, "", "#/" + name + (sub ? "/" + sub : "") + (p.toString() ? "?" + p : "")); }
    if (name === "admin" && !booted && !can("ops.read") && sub !== "checks") S.me = "ravi";       // a link straight to Admin opens as someone who may see it
    booted = true;
    if (name === "ask" && p.get("sql")) return location.replace("#/access/sql?" + new URLSearchParams(Object.assign({ sql: p.get("sql") }, p.get("run") ? { run: 1 } : {})));
    if (name === "ask" && /^Q-\d+/.test(p.get("q") || "")) { const q = D.questions.find((x) => x.id === p.get("q").split(",")[0]); p.set("q", q ? q.ask : FIRST); }
    const moved = view.name !== name || view.sub !== (sub || "");
    view = { name, sub: sub || "", p };
    if (moved) $("#sheet").scrollTop = 0;
    if (name === "ask") { ask(p); if (!A.a) render(); } else SHEET[name].open();
  }

  let want = null;                                       // where the focus goes back to after a menu
  function render() {
    const act = document.activeElement, id = act && act.closest && act.closest("#sheet") && (act.id ? "#" + CSS.escape(act.id) : act.dataset.do ? '[data-do="' + act.dataset.do + '"]' + (act.dataset.v != null ? '[data-v="' + CSS.escape(act.dataset.v) + '"]' : "") : act.dataset.lever ? '[data-lever="' + act.dataset.lever + '"][data-k="' + act.dataset.k + '"]' : null);
    plots = [];
    tip();
    $("#who").innerHTML = "<b>" + esc(me().name) + "</b><span>" + esc(me().title) + "</span>";
    $("#tabs").innerHTML = TABS.map(([v, t]) => '<a href="#/' + v + '"' + (v === view.name ? ' aria-current="page"' : "") + ">" + t + "</a>").join("");
    $("#sheet").innerHTML = view.name === "ask" ? askView() : '<div class="page">' + SHEET[view.name].html() + "</div>";
    document.title = (view.name === "ask" ? A.q || "Ask" : TABS.find((t) => t[0] === view.name)[1]) + " | Quarry";
    document.querySelectorAll("#sheet .stack").forEach((t) => {      // on a phone each row is a list, so its values carry the column names
      const names = [...t.querySelectorAll("thead th")].map((x) => x.textContent);
      t.querySelectorAll("tbody tr").forEach((r) => [...r.children].forEach((c, i) => { if (i && names[i]) c.dataset.l = names[i]; }));
    });
    drawAll();
    const el = $(id || want || "#none", $("#sheet"));
    if (el) { el.focus({ preventScroll: true }); if (!$(".wait")) want = null; }
    else if (id && !want) $("#sheet").focus({ preventScroll: true });        // what had the focus is gone: keep the place
  }

  /* ---------- events */
  document.addEventListener("click", (e) => {
    const p = e.target.closest("[data-pop]");
    if (p && pop) { const x = pop.items[+p.dataset.pop], from = pop.btn.dataset; close(true); if (from.do) want = '[data-do="' + from.do + '"][data-v="' + from.v + '"]'; return x.run(); }
    if (pop && !e.target.closest("#pop")) { const was = pop.btn; close(); if (was.contains(e.target)) return; }
    const cell = e.target.closest("[data-cell]");
    if (cell) return select(cell);
    const b = e.target.closest("[data-do]");
    if (b && !b.disabled) ACT[b.dataset.do](b);
  });
  function select(td) {
    A.cell = td.dataset.cell.split(",").map(Number);
    document.querySelectorAll(".sheet .on").forEach((x) => x.classList.remove("on"));
    document.querySelectorAll('.sheet td[tabindex="0"]').forEach((x) => { x.tabIndex = -1; });
    td.tabIndex = 0;
    td.parentNode.firstChild.classList.add("on");
    td.closest("table").querySelector(".abc").children[A.cell[1] + 1].classList.add("on");
    $("#ref").innerHTML = ref(A.a, A.cell);
    td.focus();
  }
  $("#ask").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("#q").value.trim(), h = "#/ask?" + new URLSearchParams({ q });
    if (!q) return $("#q").focus();
    if (location.hash === h) route(); else location.hash = h;
  });
  $("#who").addEventListener("click", (e) => {
    if (pop) return;
    e.stopPropagation();
    open($("#who"), D.people.map((p) => ({ t: p.name, s: p.title, on: p.id === S.me, run: () => ACT.be({ dataset: { v: p.id } }) })), "Who is asking");
  });
  document.addEventListener("change", (e) => {
    const t = e.target, k = t.dataset.k;
    if (!k || !A.what) return SHEET[view.name] && SHEET[view.name].change && SHEET[view.name].change(t);
    if (view.name !== "ask") return SHEET[view.name].change(t);
    if (k === "response") A.what.response = +t.value;
    else {
      const lv = A.what.levers[+t.dataset.lever];
      if (k === "to") lv.to = t.value === "" ? 0 : +t.value;
      else if (k === "what") { lv.what = t.value; if (lv.what === "discount" && lv.to < 0) lv.to = 0; if (lv.what === "discount" && lv.to > 90) lv.to = 90; }
      else if (t.value) lv.where[k] = [t.value]; else delete lv.where[k];
    }
    rethink();
  });
  document.addEventListener("keydown", (e) => {
    if (pop) {
      const all = [...document.querySelectorAll("#pop button")], i = all.indexOf(document.activeElement);
      if (e.key === "Escape") { e.preventDefault(); close(true); }
      else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); all[(i + (e.key === "ArrowDown" ? 1 : -1) + all.length) % all.length].focus(); }
      else if (e.key === "Home" || e.key === "End") { e.preventDefault(); all[e.key === "Home" ? 0 : all.length - 1].focus(); }
      else if (e.key === "Tab") close();
      else if (e.key.length === 1) { const hit = all.slice(i + 1).concat(all).find((b) => b.textContent.toLowerCase().startsWith(e.key.toLowerCase())); if (hit) hit.focus(); }
      return;
    }
    const td = e.target.closest && e.target.closest("[data-cell]"), move = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (td && move) {
      const [r, c] = td.dataset.cell.split(",").map(Number), to = $('[data-cell="' + (r + move[0]) + "," + (c + move[1]) + '"]');
      e.preventDefault();
      if (to) { select(to); to.scrollIntoView({ block: "nearest", inline: "nearest" }); }
    } else if (e.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) { e.preventDefault(); $("#q").select(); }
  });
  const hint = (e) => { const t = e.target.closest && e.target.closest("[data-tip]"); if (t && t.dataset.tip) { const r = t.getBoundingClientRect(); tip(t.dataset.tip, e.type === "focusin" ? r.left : e.clientX, e.type === "focusin" ? r.top : e.clientY); } else if (!(e.target.closest && e.target.closest("[data-plot]"))) tip(); };
  document.addEventListener("pointermove", hint);
  document.addEventListener("focusin", hint);
  $("#sheet").addEventListener("scroll", () => { close(); tip(); });
  let resizing = 0;
  addEventListener("resize", () => { close(); clearTimeout(resizing); resizing = setTimeout(drawAll, 80); });
  addEventListener("hashchange", route);
  ["pointerdown", "keydown"].forEach((t) => addEventListener(t, () => Engine.start(), { once: true }));       // warm up on the first touch, not on load
  route();
})();
