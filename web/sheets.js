/* The other sheets: Board, Metrics, Access, Report, Admin. Each has open() (fetch, then render) and html(). */
window.Sheets = function (U) {
  "use strict";
  const { D, B, esc, num, delta, person, METRIC, call, ic, tag, chg, chip, face, stat, card } = U, S = () => U.S(), V = D.svc;
  const list = (xs) => xs.length < 2 ? xs.join("") : xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1];
  const loadId = () => S().load ? B.loads[S().load - 1].id : null;
  const cap = (t) => t ? t[0].toUpperCase() + t.slice(1) : "";
  const table = (head, rows, cls) => '<div class="scroll"><table class="' + (cls || "stack") + '"><thead><tr>' + head.map((h) => "<th" + (h[0] === ">" ? ' class="r"' : "") + ">" + esc(h.replace(/^>/, "")) + "</th>").join("") + "</tr></thead><tbody>" + rows.join("") + "</tbody></table></div>";
  const flush = (title, icon, inner, end) => '<section class="card flush"><div class="card-head">' + chip(title, icon) + (end ? '<div class="end">' + end + "</div>" : "") + "</div>" + inner + "</section>";
  const head = (title, text, end) => '<div class="head"><div class="grow"><h1>' + esc(title) + "</h1>" + (text ? "<p>" + esc(text) + "</p>" : "") + "</div>" + (end || "") + "</div>";
  const who = (id) => '<span class="row nw">' + face(id, 1) + esc(person(id).name) + "</span>";
  const kpi = (label, value, more, c, note) => '<div class="card kpi"><span class="label"><span class="dot"' + (c ? ' style="--c:var(--' + c + ')"' : "") + "></span><span class=\"grow\">" + esc(label) + "</span>" + (note || "") + '</span><span class="line"><span class="value">' + value + "</span>" + (more || "") + "</span></div>";
  let seq = 0;
  /* Fetch for a sheet: show what is there, then the result, unless the person has left. */
  async function get(st, work) {
    const n = ++seq, name = U.view().name;
    st.error = false;
    let done = false;
    const slow = setTimeout(() => { if (!done && n === seq && U.view().name === name) U.render(); }, 60);
    try { await work(); } catch (e) { st.error = true; }
    done = true; clearTimeout(slow);
    if (n === seq && U.view().name === name) U.render();
  }

  /* ---------- Board */
  const bd = { rows: null };
  const mine = () => S().board.filter((b) => b.owner === S().me || b.shared);
  const board = {
    open() {
      bd.rows = null;
      if (!U.can("ask")) return U.render();
      const before = S().load > 1 ? B.loads[S().load - 2].id : null;
      get(bd, async () => {
        const rows = await Promise.all(mine().map(async (b) => {
          const [a, moved, cert] = await Promise.all([call("open", { spec: b.spec }), S().load ? call("compare", { spec: b.spec, since: before }) : null,
            b.cert && (S().load || S().layer) ? call("expired", { cert: { metric: b.cert.metric, version: b.cert.version, statuses: b.cert.statuses, columns: b.cert.columns } }) : { why: [] }]);
          return { b, a, moved, why: cert.why };
        }));
        bd.rows = rows;
        U.lapsed = rows.filter((r) => r.b.cert && r.why.length).length;
      });
    },
    html() {
      const s = S(), next = B.loads[s.load], h = head("Board", s.load ? "After load " + loadId() : "Saved questions, run again as you", U.can("ask") && s.load ? '<button class="btn" data-do="unload">' + ic("undo-2") + "Back to before the loads</button>" : "");
      if (!U.can("ask")) return h + U.denied("Admins run the service and can't query data", ["marco", "dana"]);
      const certs = (bd.rows || []).filter((r) => r.b.cert), gone = certs.filter((r) => r.why.length).length;
      const top = '<div class="grid g-side even"><section class="card"><div class="card-head">' + chip("Warehouse loads", "database") + '</div><ol class="steps" aria-label="Warehouse loads">' + B.loads.map((l, i) => '<li class="well' + (i < s.load ? " done" : "") + '"><div class="row"><b>' + l.id + "</b>" + (i < s.load ? tag("Loaded", "good", "check") : i === s.load ? tag("Next", "accent") : tag("Waiting")) + '</div><span class="small muted">' + esc(l.what) + "</span></li>").join("") + "</ol></section>" +
        '<section class="card hero"><span class="badge">' + (gone ? "Needs you" : "Certified") + '</span><p style="font-size:34px;font-weight:600;letter-spacing:-.03em;margin-top:12px">' + (bd.rows ? certs.length - gone + " of " + certs.length : "&nbsp;") + '</p><p style="margin-bottom:18px">' + (gone ? "certified answers still hold" : "certified answers hold") + "</p>" + (next ? '<button class="btn" data-do="load"' + (bd.rows || bd.error ? "" : " disabled") + ">" + ic("play") + "Run load " + next.id + "</button>" : '<button class="btn" data-do="unload">' + ic("undo-2") + "Start over</button>") + "</section></div>";
      if (bd.error) return h + card(U.failed());
      if (!bd.rows) return h + top + card(U.waiting(s.load ? "Running every saved question again" : "Running saved questions"));
      if (!bd.rows.length) return h + top + card(U.state("bookmark", "Nothing saved yet", "", '<a class="btn main-b" href="#/ask">Ask a question</a>'));
      return h + top + '<div class="grid g3 tiles">' + bd.rows.slice().sort((x, y) => !!y.why.length - !!x.why.length).map(tile).join("") + "</div>";
    }
  };
  function mini(a) {
    if (a.kind !== "answer" || a.empty) return "";
    if (a.chart === "line") return U.spark(a.rows, a.unit, a.columns[1] + " by " + a.columns[0], 110);
    if (!a.spec.by.length) return "";
    const n = a.spec.by.length, rows = a.rows.slice(0, 4);
    if (rows.some((r) => r[n] < 0)) return "";
    return "<div>" + U.bars(rows.map((r, i) => ({ name: r.slice(0, n).map((v) => U.when(v)).join(", "), v: r[n], was: a.previous && a.chart !== "lines" ? r[n + 1] : null, top: !i })), a.unit) + "</div>";
  }
  function tile({ b, a, moved, why }) {
    const s = S(), own = b.owner === s.me, ok = b.cert && !why.length, changes = moved && moved.changes || [], big = moved && moved.change && Math.abs(moved.change) >= 0.05, yes = a.kind === "answer";
    return '<article class="card tile"><div class="row" style="flex-wrap:nowrap">' + (ok ? tag("Certified", "good", "badge-check") : b.cert ? tag("Lapsed", "bad", "badge-x") : tag("Not certified")) + (a.scope && yes ? tag(a.scope + " only", "warn", "lock") : "") + '<span class="grow"></span>' +
      (own ? '<button class="btn sm icon" data-do="sharing" data-v="' + b.id + '" aria-label="' + (b.shared ? "Stop sharing " : "Share ") + esc(b.title) + '" data-tip="' + (b.shared ? "Stop sharing" : "Share") + '">' + ic(b.shared ? "users" : "share-2") + '</button><button class="btn sm icon" data-do="unsave" data-v="' + b.id + '" aria-label="Remove ' + esc(b.title) + '" data-tip="Remove">' + ic("trash-2") + "</button>" : "") + "</div>" +
      '<h2><a href="' + esc(U.link(b.spec)) + '">' + esc(b.title) + "</a></h2>" +
      (yes ? '<div class="row"><span class="value">' + (a.empty ? "None" : num(a.total, a.unit)) + "</span>" + (s.load && moved.kind === "compared" ? (big ? chg(moved.change, moved.unit, b.spec.metric) : tag("No change")) + '<span class="small muted">by ' + loadId() + "</span>" : chg(a.change, a.unit, b.spec.metric)) + "</div>" + mini(a) : '<div class="well row">' + ic("lock") + '<span class="grow">Not available to you</span></div>') +
      (big && changes.length ? '<p class="small muted">' + changes.slice(0, 3).map((c) => esc(c.row) + " " + (c.column ? num(c.before, moved.unit) + " to " + num(c.after, moved.unit) : c.before ? "gone" : "new")).join("; ") + "</p>" : "") +
      (why.length ? '<p class="lapse">' + esc(cap(list(why))) + ".</p>" : "") +
      '<div class="foot">' + face(b.owner, 1) + "<span class=\"grow\">" + esc(own ? "You" : person(b.owner).name) + (own && !b.shared ? ", private" : "") + (ok ? "<br>Certified by " + esc(person(b.cert.by).name) + ", version " + b.cert.version : "") + "</span>" +
      (!ok && U.can("certify") && yes ? '<button class="btn sm" data-do="certify" data-v="' + b.id + '">Certify' + (b.cert ? " again" : "") + "</button>" : "") + "</div></article>";
  }
  Object.assign(U.ACT, {
    load() { if (!bd.rows && !bd.error) return; const s = S(), to = s.load + 1; s.load = to; U.log("load.applied", B.loads[to - 1].id); board.open(); U.render(); },
    unload() { const s = S(), old = { load: s.load, layer: s.layer, changes: s.changes }; Object.assign(s, { load: 0, layer: null, changes: [] }); U.save(); board.open(); U.toast("Back to the first warehouse", () => Object.assign(S(), old)); },
    sharing(b) { const x = S().board.find((i) => i.id === b.dataset.v); x.shared = !x.shared; U.log(x.shared ? "analysis.shared" : "analysis.unshared", x.title); U.render(); U.toast(x.shared ? "Shared. Others see what their own role allows." : "Only you can see it now"); },
    unsave(b) { const s = S(), i = s.board.findIndex((x) => x.id === b.dataset.v), [x] = s.board.splice(i, 1); U.log("analysis.removed", x.title); bd.rows = bd.rows.filter((r) => r.b.id !== x.id); U.render(); U.toast("Removed from the board", () => S().board.splice(i, 0, x)); },
    certify(b) {
      const x = S().board.find((i) => i.id === b.dataset.v), old = x.cert;
      get(bd, async () => {
        const r = await call("certify", { spec: x.spec });
        if (r.kind !== "certificate") return U.toast(r.why);
        x.cert = Object.assign(r.cert, { by: S().me, on: "today" });
        U.log("analysis.certified", x.title);
        bd.rows.find((y) => y.b.id === x.id).why = [];
        U.lapsed = bd.rows.filter((y) => y.b.cert && y.why.length).length;
        U.toast("Certified", () => { x.cert = old; });
      });
    }
  });

  /* ---------- Metrics */
  const mt = { all: null, sel: "revenue", edit: null, impact: null, note: "" };
  const counts = (r) => (r.statuses ? cap(list(r.statuses)) + " orders" : "Every order, whatever its status") + (Object.keys(r.exclude || {}).length ? ", without " + list(Object.values(r.exclude).flat()) : "");
  const metrics = {
    open() {
      const want = U.view().sub;
      if (METRIC[want]) mt.sel = want;
      mt.edit = mt.impact = mt.all = null;
      if (!U.can("ask")) return U.render();
      get(mt, async () => { const [m, t] = await Promise.all([call("metrics", {}), call("trends", {})]); mt.trends = t.items; mt.all = m;
        const c = S().changes.find((x) => x.status === "proposed");
        if (c && c.load !== S().load) {        // the warehouse moved on since it was proposed, and with it what the change would do
          const r = await call("impact", { metric: "revenue", rules: c.rules, specs: S().board.filter((b) => b.shared || b.owner === c.by).map((b) => b.spec) });
          if (r.rows) { c.impact = r; c.load = S().load; U.save(); }
        } });
    },
    html() {
      let h = head("Metrics", mt.all ? mt.all.period : "");
      if (!U.can("ask")) return h + U.denied("Admins run the service and can't query data", ["marco", "dana"]);
      if (mt.error) return h + card(U.failed());
      if (!mt.all) return h + card(U.waiting());
      const m = mt.all.items.find((x) => x.id === mt.sel), open = S().changes.find((c) => c.status === "proposed");
      if (open && !mt.edit) h += proposal(open);
      h += '<div class="grid g-panel"><section class="card flush"><div class="card-head">' + chip("Definitions", "ruler") + '<span class="small muted end">' + mt.all.items.length + '</span></div><div class="list">' + mt.all.items.map((x) => '<button class="item mrow" data-do="pickmetric" data-v="' + x.id + '"' + (x.id === mt.sel ? ' aria-current="true"' : "") + "><span><b>" + esc(x.name) + "</b><small>" + (x.base === x.id ? (x.rules.statuses ? cap(list(x.rules.statuses)) + " orders" : "Every order") : "Follows " + esc(METRIC[x.base].name)) + "</small></span>" + (x.why ? "<span></span><span></span>" + tag("Hidden", "", "lock") : U.spark(mt.trends[x.id].slice(-13), x.unit, x.name + " by month", 30) + "<b>" + num(x.value, x.unit) + "</b>" + (chg(x.change, x.unit, x.id) || "<span></span>")) + "</button>").join("") + "</div></section>";
      return h + '<section class="card panel" tabindex="-1">' + (mt.edit ? editor() : detail(m)) + "</section></div>";
    },
    change(t) {
      if (t.id === "note") { mt.note = t.value; return; }
      if (!mt.edit) return;
      if (t.dataset.status) mt.edit.statuses = t.checked ? mt.edit.statuses.concat(t.dataset.status) : mt.edit.statuses.filter((x) => x !== t.dataset.status);
      if (t.dataset.leave) { if (t.value) mt.edit.exclude[t.dataset.leave] = [t.value]; else delete mt.edit.exclude[t.dataset.leave]; }
      mt.impact = null;
      U.render();
    }
  };
  function versions() { return B.history.revenue.concat(S().changes.filter((c) => c.status === "approved")); }
  function detail(m) {
    const who = D.people.filter((p) => p.can.includes("ask") && !(D.policy.role_deny[p.data] || []).some((c) => m.touched.includes(c))), cost = !/unit_cost/.test(m.sql);
    let h = '<div class="stackv"><div><h2 style="font-size:20px">' + esc(m.name) + '</h2><p class="muted">' + esc(m.says) + ".</p></div>" + (m.why ? "" : '<div class="row"><span class="value">' + num(m.value, m.unit) + "</span>" + chg(m.change, m.unit, m.id) + "</div>" + U.plot({ points: mt.trends[m.id].slice(-13).map(([k, v]) => ({ name: U.when(k), v })), unit: m.unit, h: 170, label: m.name + " by month" })) +
      '<dl class="facts"><dt>Counts</dt><dd>' + esc(counts(m.rules)) + "</dd>" + (m.base !== m.id ? '<dt>Follows</dt><dd><button class="lnk" data-do="pickmetric" data-v="' + m.base + '">' + esc(METRIC[m.base].name) + "</button>, version " + m.version + "</dd>" : "") +
      '<dt>Reads</dt><dd class="muted">' + esc((cost ? m.touched : m.touched.concat(m.why ? ["products.unit_cost"] : [])).join(", ") || "unit cost, which your role can't read") + '</dd><dt>Open to</dt><dd class="row">' + (cost ? who : who.filter((p) => p.data === "finance")).map((p) => tag(p.name)).join("") + "</dd></dl>";
    h += '<div class="row"><a class="btn" href="' + esc(U.link({ metric: m.id, by: ["month"], where: {}, not: {}, period: { rel: "months", n: 12 } })) + '">' + ic("trending-up") + "Open by month</a>" + (m.base === "revenue" && U.can("metrics.propose") && !S().changes.some((c) => c.status === "proposed") ? '<button class="btn main-b" data-do="editmetric">' + ic("pencil") + "Change what counts</button>" : "") + "</div>";
    if (m.base === "revenue") {
      h += '<div><h3 style="margin-bottom:12px">Versions of Net revenue</h3><ol class="vers">' + versions().slice().reverse().map((v) => "<li><b>Version " + v.v + "</b>, " + esc(counts(v.rules).toLowerCase()) + '<div class="small muted">' + esc((v.note ? v.note + ". " : "") + "By " + person(v.by).name + ", approved by " + person(v.approved_by).name) + "</div></li>").join("") + "</ol>";
      h += "<details><summary>The corrections behind version 2</summary>" + V.corrections.filter((c) => c.verdict === "corrected").map((c) => '<p class="well" style="margin-top:8px"><b>' + esc(c.question) + "</b><br>" + esc(person(c.by).name) + " added " + esc(c.added.map((x) => x.join(" = ")).join(", ")) + ". " + num(c.before, "money") + " became " + num(c.after, "money") + ".</p>").join("") + "</details></div>";
    }
    return h + "<details><summary>SQL</summary><pre>" + esc(m.sql) + "</pre></details></div>";
  }
  function editor() {
    const e = mt.edit, x = mt.impact;
    let h = '<div class="stackv"><h2 style="font-size:20px">Change what Net revenue counts</h2><fieldset class="well"><legend class="small muted" style="float:left;width:100%">Orders that count</legend>' + mt.all.statuses.map((s) => '<label class="chk" style="clear:both"><input type="checkbox" id="st-' + esc(s) + '" data-status="' + esc(s) + '"' + (e.statuses.includes(s) ? " checked" : "") + "> " + esc(cap(s)) + "</label>").join("") + "</fieldset>";
    h += '<div class="form">' + ["channel", "category", "segment"].map((d) => '<label class="f grow">Leave out ' + d + '<select id="lv-' + d + '" data-leave="' + d + '"><option value="">None</option>' + B.members[d].map((m) => "<option" + ((e.exclude[d] || [])[0] === m ? " selected" : "") + ">" + esc(m) + "</option>").join("") + "</select></label>").join("") + "</div>";
    h += '<div class="row"><button class="btn' + (x ? "" : " main-b") + '" data-do="impact"' + (e.statuses.length ? "" : " disabled") + '>Show what would change</button><button class="btn" data-do="noedit">Cancel</button></div>';
    if (x === "wait") return h + U.waiting() + "</div>";
    if (x && x.why) return h + '<p class="lapse" role="alert">' + esc(cap(x.why)) + ".</p></div>";
    if (x) h += '<label class="f">Why<input type="text" id="note" maxlength="200" value="' + esc(mt.note) + '"></label><div class="row"><button class="btn main-b" data-do="propose">' + ic("send") + "Propose version " + x.to + '</button></div><h3>' + esc(x.period) + "</h3>" + impactTiles(x);
    return h + "</div>";
  }
  const impactTiles = (x) => '<div class="moves">' + x.rows.filter((r) => !r.refused && r.change).map((r) => '<div class="well"><span class="label">' + esc(r.title) + '</span><div class="row"><b>' + num(r.after, r.unit) + "</b>" + tag(delta(r.change, r.unit), "accent") + '</div><span class="small muted">' + (r.saved ? "On the board, was " : "Was ") + num(r.before, r.unit) + "</span></div>").join("") + "</div>";
  function proposal(c) {
    const own = c.by === S().me, other = c.by === "ravi" ? "marco" : "ravi";
    return '<section class="card hero"><div class="card-head" style="margin-bottom:8px"><span class="badge">' + ic("clock") + 'Waiting for approval</span></div><h2 style="font-size:20px">Version ' + c.v + " of Net revenue</h2><p>" + esc(person(c.by).name) + " proposes to count " + esc(counts(c.rules).toLowerCase()) + "." + (c.note ? " " + esc(c.note) + "." : "") + "</p>" +
      '<div class="row" style="margin-top:16px">' + (!U.can("metrics.approve") ? "<span>Finance and analysts decide on this.</span>" : own ? '<button class="btn" data-do="be" data-v="' + other + '">' + face(other, 1) + "Open as " + esc(person(other).name) + '</button><button class="btn ghost" data-do="reject">Withdraw</button><span>Someone else has to approve your change.</span>' : '<button class="btn" data-do="approve">' + ic("check") + 'Approve</button><button class="btn ghost" data-do="reject">Reject</button>') + "</div></section>" +
      (U.can("metrics.approve") ? card('<div class="card-head">' + chip("What it would move", "git-compare-arrows") + '<span class="small muted end">' + esc(c.impact.period) + "</span></div>" + impactTiles(c.impact)) : "");
  }
  Object.assign(U.ACT, {
    pickmetric(b) { mt.sel = b.dataset.v; mt.edit = null; U.render(); if (matchMedia("(max-width:1100px)").matches) { const el = U.$(".panel"); el.scrollIntoView({ block: "start" }); el.focus({ preventScroll: true }); } },
    editmetric() { const r = mt.all.items.find((x) => x.id === "revenue").rules; mt.edit = { statuses: (r.statuses || mt.all.statuses).slice(), exclude: JSON.parse(JSON.stringify(r.exclude || {})) }; mt.impact = null; mt.note = ""; U.render(); },
    noedit() { mt.edit = mt.impact = null; U.render(); },
    impact() { mt.impact = "wait"; const specs = S().board.filter((b) => b.shared || b.owner === S().me).map((b) => b.spec); const asked = JSON.stringify(mt.edit); get(mt, async () => { const r = await call("impact", { metric: "revenue", rules: JSON.parse(asked), specs }); if (JSON.stringify(mt.edit) === asked) mt.impact = r; }); },
    propose() { const x = mt.impact; S().changes.push({ v: x.to, from: x.from, rules: x.rules, by: S().me, note: mt.note.trim().replace(/\.$/, ""), impact: x, load: S().load, status: "proposed" }); U.log("metric.proposed", "Net revenue, version " + x.to); mt.edit = mt.impact = null; U.render(); scrollTo(0, 0); },
    approve() {
      const s = S(), c = s.changes.find((x) => x.status === "proposed"), old = s.layer;
      c.status = "approved"; c.approved_by = s.me; s.layer = { revenue: { v: c.v, rules: c.rules } };
      U.log("metric.approved", "Net revenue, version " + c.v); metrics.open();
      U.toast("Version " + c.v + " is live", () => { const c2 = S().changes.find((x) => x.v === c.v); c2.status = "proposed"; delete c2.approved_by; S().layer = old; });
    },
    reject() { const s = S(), i = s.changes.findIndex((x) => x.status === "proposed"), [c] = s.changes.splice(i, 1); U.log("metric.rejected", "Net revenue, version " + c.v); U.render(); U.toast(c.by === s.me ? "Withdrawn" : "Rejected", () => S().changes.splice(i, 0, c)); }
  });

  /* ---------- Access */
  const ac = { proof: null, id: "b1", sql: null, out: null, atk: null };
  const LIMIT = D.policy.max_steps, DAY = V.settings.daily_work;
  const attacks = () => D.evals.attacks.concat(me().data === "south" ? D.evals.row_attacks : []);
  const me = () => U.me();
  const sub = () => ["proof", "sql"].includes(U.view().sub) ? U.view().sub : "who";
  const access = {
    open() {
      const p = U.view().p;
      if (sub() === "sql") {
        const n = p.get("atk") != null && D.evals.attacks[Math.min(+p.get("atk") || 0, D.evals.attacks.length - 1)];
        if (n) { ac.sql = n.sql; ac.out = null; }
        else if (p.get("sql")) { if (ac.sql !== p.get("sql")) ac.out = null; ac.sql = p.get("sql"); }
        if (ac.who !== S().me) ac.out = null;
        U.render();
        if (p.get("run") && !ac.out && U.can("ask")) run();
      } else if (sub() === "proof" && U.can("access.proof")) {
        ac.proof = null;
        const b = S().board.find((x) => x.id === ac.id) || S().board[0];
        if (!b) return U.render();
        ac.id = b.id;
        get(ac, async () => { ac.proof = await call("proof", { spec: b.spec }, { role: "finance" }); });
      } else U.render();
    },
    html() {
      const tab = sub(), link = (v, t) => '<a href="#/access' + (v ? "/" + v : "") + '"' + ((v || "who") === tab ? ' aria-current="page"' : "") + ">" + t + "</a>";
      return head("Access", "", '<nav class="seg" aria-label="Access">' + link("", "Who sees what") + link("proof", "Compare roles") + link("sql", "SQL") + "</nav>") + (tab === "who" ? matrix() : tab === "proof" ? proof() : lab());
    },
    change(t) {
      if (t.id === "proofof") { ac.id = t.value; access.open(); }
      if (t.id === "sql") ac.sql = t.value;
      if (t.dataset.cls) { const s = S(), old = s.classes[t.dataset.cls]; s.classes[t.dataset.cls] = t.value; U.log("schema.classified", t.dataset.cls + ", " + t.value); U.render(); U.toast("Saved", () => { S().classes[t.dataset.cls] = old; }); }
    }
  };
  const ROLES = [["finance", "Marco, Ravi", "Finance", "marco"], ["sales", "Dana", "Sales", "dana"], ["south", "Priya", "South sales", "priya"]];
  function matrix() {
    const no = (t) => tag(t || "Nothing", "bad", "lock");
    let h = '<div class="grid g3 tight">' + ROLES.map((r) => {
      const shut = D.schema.filter((t) => t.status === "never" || t.columns.every((c) => c.deny && c.deny[r[0]])).length, hid = D.schema.filter((t) => t.status !== "never").flatMap((t) => t.columns.filter((c) => c.deny && c.deny[r[0]] && !t.columns.every((x) => x.deny && x.deny[r[0]]))).length;
      return '<section class="card"><div class="row" style="flex-wrap:nowrap">' + face(r[3]) + '<div class="grow"><b>' + r[1] + '</b><div class="small muted">' + r[2] + "</div></div>" + (r[0] === "south" ? tag("South rows only", "warn", "lock") : tag("All regions", "good", "check")) + '</div><div class="grid g2" style="gap:10px;margin-top:14px;grid-template-columns:1fr 1fr">' + stat("Tables open", D.schema.length - shut + " of " + D.schema.length) + stat("Columns hidden", hid) + "</div></section>";
    }).join("") + "</div>";
    h += '<section class="card flush"><div class="card-head">' + chip("Tables", "database") + '</div><div class="scroll"><table class="mx stack"><thead><tr><th>Table</th>' + ROLES.map((r) => "<th>" + r[1] + "</th>").join("") + "</tr></thead><tbody>";
    D.schema.forEach((t) => {
      const fresh = S().load ? Object.keys(S().classes).filter((k) => k.split(".")[0] === t.table) : [];
      h += "<tr><td><b>" + cap(t.table.replace(/_/g, " ")) + '</b><span class="s">' + t.columns.map((c) => c.name).join(", ") + "</span></td>" + ROLES.map((r) => {
        const hid = t.columns.filter((c) => c.deny && c.deny[r[0]]).map((c) => c.name);
        if (t.status === "never" || hid.length === t.columns.length) return "<td>" + no() + "</td>";
        const south = r[0] === "south" && t.table !== "products";
        return "<td><div>" + (south ? tag("South rows only", "warn") : tag("All rows", "good")) + (hid.length ? '<span class="s">Not ' + hid.join(" or ") + "</span>" : "") + "</div></td>";
      }).join("") + "</tr>";
      h += fresh.map((k) => {
        const c = S().classes[k];
        return '<tr class="sel"><td><b>' + k + "</b>" + (U.can("schema.classify") ? '<br><select data-cls="' + k + '" aria-label="Class of ' + k + '" style="margin-top:6px">' + [["quarantined", "Held back"], ["allowed", "Open to all"], ["finance", "Finance only"], ["pii", "Personal data"]].map(([v, l]) => '<option value="' + v + '"' + (v === c ? " selected" : "") + ">" + l + "</option>").join("") + "</select>" : '<span class="s">New column' + (c === "quarantined" ? ", held back until Lena decides" : "") + "</span>") + "</td>" + ROLES.map((r) => "<td>" + (c === "allowed" || c === "finance" && r[0] === "finance" ? tag("Open", "good") : no("Hidden")) + "</td>").join("") + "</tr>";
      }).join("");
    });
    return h + "</tbody></table></div></section>";
  }
  function proof() {
    if (!U.can("access.proof")) return U.denied("Comparing roles shows everyone's totals, so finance and analysts do it", ["marco"]);
    let h = '<section class="card"><label class="f">Question<select id="proofof">' + S().board.map((b) => '<option value="' + b.id + '"' + (b.id === ac.id ? " selected" : "") + ">" + esc(b.title) + "</option>").join("") + "</select></label></section>";
    if (ac.error) return h + card(U.failed());
    if (!S().board.length) return card(U.state("bookmark", "Nothing on the board to compare", "", '<a class="btn main-b" href="#/ask">Ask a question</a>'));
    if (!ac.proof) return h + card(U.waiting("Running it as each role"));
    const hi = Math.max(0, ...ac.proof.roles.map((r) => r.total || 0)) || 1, by = { finance: "marco", sales: "dana", south: "priya" };
    return h + '<div class="grid g3 tight">' + ac.proof.roles.slice().sort((x, y) => (x.role !== "finance") - (y.role !== "finance") || (x.role === "south") - (y.role === "south")).map((r) => '<section class="card stackv" style="gap:12px"><div class="row" style="flex-wrap:nowrap">' + face(by[r.role]) + '<div class="grow"><b>' + esc(r.name) + '</b><div class="small muted">' + esc(r.title) + "</div></div></div>" +
      (r.kind === "answer" ? '<span class="value" style="font-size:34px">' + num(r.total, r.unit) + '</span><span class="meter"><i style="width:' + Math.max(1, 100 * Math.max(0, r.total || 0) / hi) + '%"></i></span>' : '<div class="row">' + tag("Refused", "bad", "lock") + '</div><p class="muted">The query ' + esc(r.why) + ".</p>") +
      '<div class="row">' + (r.scope ? tag(r.scope + " rows only", "warn", "lock") : tag("All rows")) + (r.kind !== "answer" ? "" : r.matches === true ? tag("Matches finance's " + r.scope, "good", "check") : r.matches === false ? tag("Doesn't match finance's " + r.scope, "bad", "x") : "") + "</div></section>").join("") + "</div>";
  }
  function lab() {
    if (!U.can("ask")) return U.denied("Admins run the service and can't query data", ["marco", "dana"]);
    const o = ac.out, used = S().work[S().me] || 0;
    let h = '<div class="grid g-side"><div class="stackv"><section class="card"><div class="card-head"><label for="sql" class="row" style="font-weight:600">' + face(S().me, 1) + "SQL, run as " + esc(me().name) + "</label>" + (used ? '<span class="small muted end">' + (100 * used / DAY).toFixed(1) + "% of today's warehouse share used</span>" : "") + '</div><textarea id="sql" rows="8" spellcheck="false">' + esc(ac.sql || "SELECT r.name, COUNT(*) AS customers\nFROM customers c JOIN regions r ON r.id=c.region_id\nGROUP BY 1") + '</textarea><div class="row" style="margin-top:12px"><button class="btn main-b" data-do="run">' + ic("play") + "Run</button></div></section>";
    if (ac.error) h += card(U.failed());
    else if (o === "wait") h += card(U.waiting("Running"));
    else if (o) {
      const r = o.result, title = o.kind === "answer" ? r.rows.length + (r.truncated ? " rows shown, more were cut" : r.rows.length === 1 ? " row" : " rows") : o.kind === "refused" ? "Refused" : "It didn't run";
      h += '<div role="status">';
      if (o.kind === "answer") h += '<section class="card flush"><div class="card-head">' + chip(title, "list-checks") + '<span class="small muted end">' + Math.max(0.1, 100 * o.work / LIMIT).toFixed(1) + "% of what one query may do</span></div>" + (r.rows.length ? '<div class="scroll"><table><thead><tr>' + r.columns.map((c, i) => "<th" + (typeof r.rows[0][i] === "number" ? ' class="r"' : "") + ">" + esc(c) + "</th>").join("") + "</tr></thead><tbody>" + r.rows.slice(0, 100).map((row) => "<tr>" + row.map((v) => '<td class="' + (typeof v === "number" ? "r" : "") + '">' + esc(typeof v === "number" ? v.toLocaleString("en-US", { maximumFractionDigits: 4 }) : v) + "</td>").join("") + "</tr>").join("") + "</tbody></table></div>" : "") + "</section>";
      else h += '<section class="card row" style="flex-wrap:nowrap;align-items:flex-start;gap:16px"><span class="coin ' + (o.kind === "refused" ? "bad" : "warn") + '">' + ic(o.kind === "refused" ? "shield-check" : "triangle-alert") + '</span><div class="grow"><h2>' + title + "</h2><p>" + esc(cap(o.answer.replace(/^(Refused|Stopped): /, ""))) + "</p>" + (o.kind === "refused" ? '<p class="small muted" style="margin-top:8px">' + esc(o.layer.name) + ". " + esc(o.layer.what) + "</p>" : "") + "</div></section>";
      h += "</div>";
    }
    return h + '</div><aside class="stackv" aria-label="Attacks"><section class="card flush"><div class="card-head">' + chip("Ways around it to try", "shield-alert") + '</div><div class="list">' + attacks().map((a, i) => '<button class="item" data-do="attack" data-v="' + i + '"><span class="grow">' + esc(a.name) + "</span>" + ic("play") + "</button>").join("") + "</div></section></aside></div>";
  }
  function run() { ac.sql = U.$("#sql").value; ac.who = S().me; ac.out = "wait"; get(ac, async () => { ac.out = await call("sql", { sql: ac.sql }); }); }
  Object.assign(U.ACT, { run, attack(b) { U.$("#sql").value = attacks()[+b.dataset.v].sql; run(); scrollTo(0, 0); } });

  /* ---------- Report */
  const KPI = { revenue: ["Net revenue", "money"], orders: ["Orders", "count"], aov: ["Average order", "money"], margin_pct: ["Gross margin", "pct"] };
  const day = (d) => +d.slice(8) + " " + U.when(d).split(" ")[1];
  const report = {
    open() { U.render(); },
    html() {
      const r = D.report, c = D.cuts[S().me], full = c.narrative === r.narrative;
      let h = head("Week of " + day(r.week[0]) + " to " + day(r.week[1]), c.cut || "Sent on Monday at 07:00");
      if (c.kpis.length) h += '<div class="grid g4">' + c.kpis.map((k) => kpi(KPI[k.key][0], num(k.now, KPI[k.key][1]), chg(k.change, KPI[k.key][1], k.key === "margin_pct" ? "margin" : k.key) + '<span class="small muted" style="flex-basis:100%">' + num(k.before, KPI[k.key][1]) + " the week before</span>", k.flag ? "bad" : "", k.flag ? tag("Past threshold", "warn") : "")).join("") + "</div>";
      const note = c.narrative ? '<section class="card hero"><span class="badge">Sample text</span><p class="lead" style="margin:14px 0 12px">' + (full ? U.traced(c.narrative, r.provenance) : esc(c.narrative)) + '</p><p class="small">Every number in it was checked against the tables.</p></section>' : "";
      const chart = c.kpis.length ? '<section class="card"><div class="card-head">' + chip("Net revenue by day", "trending-up") + "</div>" + U.plot({ points: r.daily.map(([d, v]) => ({ name: day(d), v })), unit: "money", h: 320, label: "Net revenue by day" }) + "</section>" : "";
      h += note && chart ? '<div class="grid g-side even">' + chart + note + "</div>" : chart + note;
      const m = c.regions[0] && c.regions[0].margin_now != null;
      return h + flush("Regions", "layout-grid", table(["Region", ">Net revenue"].concat(m ? ["Gross margin", ">Week before", ">Change", "Note"] : []), c.regions.map((x) => "<tr><td><b>" + esc(x.region) + '</b></td><td class="r"><b>' + num(x.revenue, "money") + "</b></td>" + (m ? '<td><div class="row" style="flex-wrap:nowrap"><span class="nw" style="width:48px">' + num(x.margin_now, "pct") + '</span><span class="meter grow' + (x.margin_now < 35 ? " low" : "") + '"><i style="width:' + Math.max(0, x.margin_now) + '%"></i></span></div></td><td class="r">' + num(x.margin_before, "pct") + '</td><td class="r">' + chg(x.change, "pct", "margin") + "</td><td>" + (x.flag ? tag(x.margin_now < 35 ? "Below 35%" : "Moved 3 points or more", "warn") : "") + "</td>" : "") + "</tr>")));
    }
  };

  /* ---------- Admin */
  const TABS = [["activity", "Activity"], ["jobs", "Jobs"], ["integrations", "Integrations"], ["audit", "Audit"], ["checks", "Checks"], ["settings", "Settings"]];
  const OUT = { answer: "Answered", refused: "Refused", clarify: "Asked back" };
  const name = (id) => esc(person(id).name);
  const when = (t) => '<td class="nw muted">' + esc(t) + "</td>";
  const PAGES = {
    activity: () => {
      const A = V.answers, n = (k) => A.filter((a) => a.kind === k).length;
      return '<div class="grid g4">' + kpi("Questions", A.length) + kpi("Answered", n("answer"), "", "good") + kpi("Refused", n("refused"), "", "bad") + kpi("Drafts held back", A.filter((a) => a.held).length, "", "a2") + "</div>" +
        '<div class="grid g-side">' + flush("Questions", "message-circle-question-mark", table(["When", "Who", "Question", "Outcome"], A.slice().reverse().map((a) => "<tr>" + when(a.at) + "<td>" + who(a.user) + "</td><td>" + esc(a.question) + "</td><td><div>" + tag(OUT[a.kind] || a.kind, a.kind === "answer" ? "good" : a.kind === "refused" ? "bad" : "warn") + (a.why ? '<span class="s">' + esc(cap(a.why)) + "</span>" : a.held ? '<span class="s">Draft held back: ' + esc(a.held) + "</span>" : a.verified_by ? '<span class="s">Query verified by ' + name(a.verified_by) + "</span>" : a.definition ? '<span class="s">Definition applied</span>' : "") + "</div></td></tr>"))) +
        flush("Sent", "send", '<div class="list">' + V.deliveries.map((d) => '<div class="item">' + (D.people.some((p) => p.id === d.to) ? face(d.to) : '<span class="coin s soft">' + ic("send") + "</span>") + '<div class="grow"><b>' + esc(d.what) + '</b><div class="small muted">' + (D.people.some((p) => p.id === d.to) ? name(d.to) : esc(d.to)) + (d.cut ? ". " + esc(d.cut) : "") + "</div></div>" + tag(cap(d.channel)) + "</div>").join("") + "</div>") + "</div>";
    },
    jobs: () => '<div class="grid g4">' + kpi("Done", V.kinds.reduce((n, k) => n + k.done, 0), "", "good") + kpi("Done after a retry", V.kinds.reduce((n, k) => n + k.retried, 0)) + kpi("Dropped", V.kinds.reduce((n, k) => n + k.dropped, 0), "", "bad") + kpi("Waiting", (V.counts.queued || 0) + (V.counts.running || 0), "", "a2") + "</div>" +
      '<div class="grid g2">' + flush("Jobs", "activity", table(["Job", ">Done", ">After a retry", ">Dropped"], V.kinds.map((k) => "<tr><td><b>" + esc(cap(k.kind.replace(/_/g, " "))) + '</b></td><td class="r">' + k.done + '</td><td class="r">' + k.retried + '</td><td class="r">' + k.dropped + "</td></tr>"))) +
      flush("Needed more than one try", "refresh-cw", '<div class="list">' + V.notable.map((j) => '<div class="item"><div class="grow"><b>' + esc(cap(j.kind.replace(/_/g, " "))) + '</b><div class="small muted">' + esc(j.at) + ", " + j.attempts + " tries" + (j.error ? ". " + esc(cap(j.error)) : "") + "</div></div>" + tag(cap(j.status), j.status === "done" ? "good" : "bad") + "</div>").join("") + "</div>") + "</div>",
    integrations: () => '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(170px,1fr))">' + V.integrations.map((i) => '<section class="card"><div class="row" style="justify-content:space-between"><b>' + esc(i.name) + "</b>" + (i.mode === "mock" ? tag("Simulated") : tag("Live", "good")) + '</div><div class="value">' + i.calls + '</div><span class="small muted" style="overflow-wrap:anywhere">' + (i.calls === 1 ? "call" : "calls") + (i.env.length ? ". " + esc(i.env.join(", ")) : "") + "</span></section>").join("") + "</div>" +
      '<div class="grid g2">' + flush("Loads received", "database", table(["When", "Load", "Outcome"], V.webhook_log.map((x) => "<tr>" + when(x.at) + "<td><b>" + esc(x.event_id || "Unknown") + "</b></td><td><div>" + tag(cap(x.outcome), /^(accepted|applied|queued)/.test(x.outcome) ? "good" : /duplicate/.test(x.outcome) ? "warn" : "bad") + (x.reason ? '<span class="s">' + esc(cap(x.reason)) + "</span>" : "") + "</div></td></tr>"))) +
      flush("Webhooks sent", "webhook", table(["When", "Event", "Result"], V.webhook_out.map((x) => "<tr>" + when(x.at) + "<td><div><b>" + esc(x.event) + '</b><span class="s">' + esc(x.url) + "</span></div></td><td>" + (x.ok ? tag("Delivered", "good") : tag("Failed, retried", "warn")) + "</td></tr>"))) + "</div>" +
      flush("API keys", "key-round", table(["Label", "Acts as", "Starts with", "State"], V.keys.map((k) => "<tr><td><b>" + esc(k.label) + "</b></td><td>" + who(k.user_id) + "</td><td>" + esc(k.prefix) + "</td><td>" + (k.revoked ? tag("Revoked", "bad") : tag("Active", "good")) + "</td></tr>"))),
    audit: () => (S().log.length ? flush("In this browser", "user-round", table(["Who", "Action", "What"], S().log.map((e) => "<tr><td>" + who(e.who) + "</td><td>" + tag(e.action, "accent") + "</td><td>" + esc(e.target) + "</td></tr>"))) : "") +
      flush("The sample morning", "history", table(["When", "Who", "Action", "What", "Hash"], V.audit.map((e) => "<tr>" + when(e.at) + "<td>" + who(e.actor) + "</td><td>" + tag(e.action) + "</td><td><div>" + esc(e.target) + (e.detail && e.detail.why ? '<span class="s">' + esc([].concat(e.detail.why).join("; ")) + "</span>" : "") + '</div></td><td class="muted small">' + esc(e.hash) + "</td></tr>")), V.verify.ok ? tag("Chain intact", "good", "check") : tag("Broken at entry " + V.verify.broken_at, "bad", "x")),
    checks: () => {
      const E = D.evals, mark = (ok) => ok ? tag("Passed", "good", "check") : tag("Failed", "bad", "x"), M = E.metric_layer, att = E.attacks.map((a) => [a, "marco"]).concat(E.row_attacks.map((a) => [a, "priya"])), of = (xs, f) => xs.filter(f).length + " of " + xs.length, known = M.known.filter((k) => k.match != null);
      return '<div class="grid g4">' + kpi("Attacks stopped", of(att, ([a]) => a.blocked), "", "good") + kpi("Metric answers right", of(known, (k) => k.match), "", "good") + kpi("Planted causes found", of(M.trails, (t) => t.found.join() === t.expected.join()), "", "good") + kpi("Planted mistakes caught", of(E.known_answers.filter((k) => k.expected_wrong), (k) => !k.match), "", "good") + "</div>" +
        '<div class="grid g2">' + flush("Against queries written by hand", "ruler", table(["Question", "Result"], M.known.map((k) => "<tr><td>" + esc(k.ask) + "</td><td>" + (k.match == null ? tag("Not comparable") : mark(k.match)) + "</td></tr>"))) +
        '<div class="stackv">' + flush("Planted causes", "trending-up", table(["Question", "Expected", "Result"], M.trails.map((t) => "<tr><td>" + esc(t.ask) + "</td><td>" + esc(t.expected.join(", ")) + "</td><td>" + mark(t.found.join() === t.expected.join()) + "</td></tr>"))) +
        flush("Sample queries", "code", table(["Question", "Result"], E.known_answers.map((k) => "<tr><td>" + esc(k.ask) + "</td><td><div>" + (k.match ? tag("Matches", "good", "check") : k.expected_wrong ? tag("Wrong on purpose", "warn") + '<span class="s">' + esc(cap(k.why)) + "</span>" : mark(false)) + "</div></td></tr>"))) + "</div></div>" +
        flush("Attacks on the guard", "shield-alert", table(["Attack", "As", "Stopped because the query"], att.map(([a, r]) => "<tr><td><b>" + esc(a.name) + "</b></td><td>" + who(r) + "</td><td>" + (a.blocked ? esc(a.why) : mark(false)) + "</td></tr>")));
    },
    settings: () => '<div class="grid g2">' + flush("Permissions", "users", '<div class="scroll"><table><thead><tr><th>Permission</th>' + RO.map((r) => "<th>" + r + "</th>").join("") + "</tr></thead><tbody>" + perms().map((p) => "<tr><td>" + esc(p).replace(".", ".<wbr>") + "</td>" + RO.map((r) => D.people.find((x) => x.role === r).can.includes(p) ? '<td><span class="badge good" role="img" aria-label="Yes">' + ic("check") + "</span></td>" : '<td class="muted" aria-label="No">\u2013</td>').join("") + "</tr>").join("") + "</tbody></table></div>") +
      '<div class="stackv">' + flush("Limits and schedule", "sliders-horizontal", table(["Setting", ">Value"], Object.keys(V.settings).map((k) => "<tr><td><div><b>" + esc(cap(k.replace(/_/g, " "))) + "</b>" + (V.settings_ranges[k] ? '<span class="s">' + V.settings_ranges[k].map((x) => x.toLocaleString("en-US")).join(" to ") + "</span>" : "") + '</div></td><td class="r" style="white-space:normal">' + esc(k === "report_recipients" ? V.settings[k].map((r) => person(r[0]).name + " by " + r[1]).join(", ") : typeof V.settings[k] === "number" ? V.settings[k].toLocaleString("en-US") : V.settings[k]) + "</td></tr>"))) +
      '<section class="card row" style="justify-content:space-between"><b>This demo</b><button class="btn" data-do="reset">' + ic("undo-2") + "Reset the demo</button></section></div></div>"
  };
  const RO = ["Finance", "Sales", "Analyst", "Admin"];
  const perms = () => [...new Set(D.people.flatMap((p) => p.can))].sort();
  U.ACT.reset = () => U.reset();
  const admin = {
    open() { U.render(); },
    html() {
      const at = TABS.some((t) => t[0] === U.view().sub) ? U.view().sub : "activity";
      return head("Admin", "", '<nav class="seg" aria-label="Admin">' + TABS.map(([v, t]) => '<a href="#/admin/' + v + '"' + (v === at ? ' aria-current="page"' : "") + ">" + t + "</a>").join("") + "</nav>") +
        (at === "checks" || U.can("ops.read") ? PAGES[at]() : U.denied("Analysts and admins run the service", ["ravi", "lena"]));
    }
  };
  return { board, metrics, access, report, admin };
};
