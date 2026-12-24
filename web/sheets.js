/* The other sheets: Board, Metrics, Access, Report, Admin. Each has open() (fetch, then render) and html(). */
window.Sheets = function (U) {
  "use strict";
  const { D, B, esc, num, delta, person, METRIC, call } = U, S = () => U.S(), V = D.svc;
  const list = (xs) => xs.length < 2 ? xs.join("") : xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1];
  const loadId = () => S().load ? B.loads[S().load - 1].id : null;
  const cap = (t) => t ? t[0].toUpperCase() + t.slice(1) : "";
  const table = (head, rows, cls) => '<div class="scroll"><table class="plain ' + (cls || "stack") + '"><thead><tr>' + head.map((h) => "<th" + (h[0] === ">" ? ' class="r"' : "") + ">" + esc(h.replace(/^>/, "")) + "</th>").join("") + "</tr></thead><tbody>" + rows.join("") + "</tbody></table></div>";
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
      });
    },
    html() {
      const s = S(), next = B.loads[s.load];
      let h = '<div class="top"><div><h1>Board</h1><p>' + (s.load ? esc(B.loads[s.load - 1].what) : "Saved questions, run again as you each time.") + "</p></div>" + (U.can("ask") ? '<div class="row">' + (next ? '<button class="btn main" data-do="load">Run load ' + next.id + "</button>" : "") + (s.load ? '<button class="btn" data-do="unload">Back to before the loads</button>' : "") + "</div>" : "") + "</div>";
      if (!U.can("ask")) return h + U.denied("Admins run the service and can't query data.", ["marco", "dana"]);
      h += '<ol class="steps" aria-label="Warehouse loads">' + B.loads.map((l, i) => '<li class="' + (i < s.load ? "done" : "") + '">' + l.id + (i < s.load ? ", loaded" : "") + "</li>").join("") + "</ol>";
      if (bd.error) return h + U.failed();
      if (!bd.rows) return h + U.waiting(s.load ? "Running every saved question again" : "Running saved questions");
      if (!bd.rows.length) return h + '<p class="lead">Nothing saved yet. Ask something, then choose Save to board.</p><a class="btn main" href="#/ask">Ask a question</a>';
      return h + table(["Question", ">Now"].concat(s.load ? [">Moved by " + loadId()] : []).concat(["Certified", "Saved by", ""]), bd.rows.map(({ b, a, moved, why }) => {
        const own = b.owner === s.me, ok = b.cert && !why.length, changes = moved && moved.changes || [], big = moved && moved.change && Math.abs(moved.change) >= 0.05;
        return "<tr" + (why.length ? ' class="sel"' : "") + '><td><a href="' + esc(U.link(b.spec)) + '">' + esc(b.title) + "</a>" +
          (big && changes.length ? '<div class="small soft">' + changes.slice(0, 3).map((c) => esc(c.row) + " " + (c.column ? num(c.before, moved.unit) + " to " + num(c.after, moved.unit) : c.before ? "gone" : "new")).join("; ") + "</div>" : "") +
          '</td><td class="r">' + (a.kind === "answer" ? "<b>" + num(a.total, a.unit) + "</b>" + (a.scope ? '<div class="small soft">' + esc(a.scope) + " only</div>" : "") : '<span class="soft" title="' + esc(a.why) + '">Not available to you</span>') + "</td>" +
          (s.load ? '<td class="r' + (U.adverse(big ? moved.change : 0, b.spec.metric) ? " bad" : "") + '">' + (moved.kind !== "compared" ? "" : big ? delta(moved.change, moved.unit) : "No change") + "</td>" : "") +
          "<td>" + (ok ? esc(person(b.cert.by).name) + '<div class="small soft">' + esc(b.cert.on) + ", version " + b.cert.version + "</div>" : b.cert ? '<b>Lapsed</b><div class="small">' + esc(cap(list(why))) + ".</div>" : '<span class="soft">No</span>') +
          (!ok && U.can("certify") && a.kind === "answer" ? '<div><button class="lnk" data-do="certify" data-v="' + b.id + '">Certify' + (b.cert ? " again" : "") + "</button></div>" : "") + "</td><td class=\"nw\">" + esc(own ? "You" : person(b.owner).name) + (own && b.shared ? '<div class="small soft">Shared</div>' : "") + '</td><td class="nw">' +
          (own ? '<button class="lnk" data-do="sharing" data-v="' + b.id + '">' + (b.shared ? "Stop sharing" : "Share") + '</button> &nbsp; <button class="lnk" data-do="unsave" data-v="' + b.id + '">Remove</button>' : "") + "</td></tr>";
      }), "stack");
    }
  };
  Object.assign(U.ACT, {
    load() { const s = S(), to = s.load + 1; s.load = to; U.log("load.applied", B.loads[to - 1].id); board.open(); U.render(); },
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
      get(mt, async () => { mt.all = await call("metrics", {}); });
    },
    html() {
      let h = '<div class="top"><div><h1>Metrics</h1></div></div>';
      if (!U.can("ask")) return h + U.denied("Admins run the service and can't query data.", ["marco", "dana"]);
      if (mt.error) return h + U.failed();
      if (!mt.all) return h + U.waiting();
      const m = mt.all.items.find((x) => x.id === mt.sel), open = S().changes.find((c) => c.status === "proposed");
      if (open && !mt.edit) h += proposal(open);
      h += '<div class="two"><div>' + table(["Metric", ">" + mt.all.period, ">On the month before", "Counts"], mt.all.items.map((x) => '<tr class="' + (x.id === mt.sel ? "sel" : "") + '"><td><button class="lnk" data-do="pickmetric" data-v="' + x.id + '"' + (x.id === mt.sel ? ' aria-current="true"' : "") + ">" + esc(x.name) + '</button></td><td class="r">' + (x.why ? '<span class="soft">Hidden</span>' : "<b>" + num(x.value, x.unit) + "</b>") + '</td><td class="r' + (U.adverse(x.change, x.id) ? " bad" : "") + '">' + delta(x.change, x.unit) + '</td><td class="soft">' + (x.base === x.id ? (x.rules.statuses ? cap(list(x.rules.statuses)) : "Every order") : "As " + esc(METRIC[x.base].name)) + "</td></tr>")) + "</div>";
      return h + '<div class="panel" tabindex="-1">' + (mt.edit ? editor() : detail(m)) + "</div></div>";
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
    let h = "<h2>" + esc(m.name) + '</h2><p style="margin:4px 0 16px">' + esc(m.says) + ".</p><dl><dt>Counts</dt><dd>" + esc(counts(m.rules)) + "</dd>" + (m.base !== m.id ? '<dt>Follows</dt><dd><button class="lnk" data-do="pickmetric" data-v="' + m.base + '">' + esc(METRIC[m.base].name) + "</button>, version " + m.version + "</dd>" : "") +
      "<dt>Reads</dt><dd>" + esc((cost ? m.touched : m.touched.concat(m.why ? ["products.unit_cost"] : [])).join(", ") || "unit cost, which your role can't read") + "</dd><dt>Open to</dt><dd>" + esc(list((cost ? who : who.filter((p) => p.data === "finance")).map((p) => p.name))) + "</dd></dl>";
    h += '<div class="row" style="margin-top:16px"><a class="btn" href="' + esc(U.link({ metric: m.id, by: ["month"], where: {}, not: {}, period: { rel: "months", n: 12 } })) + '">Open by month</a>' + (m.base === "revenue" && U.can("metrics.propose") && !S().changes.some((c) => c.status === "proposed") ? '<button class="btn" data-do="editmetric">Change what counts</button>' : "") + "</div>";
    if (m.base === "revenue") {
      h += '<section class="sec"><h2>Versions of Net revenue</h2><ol class="list">' + versions().slice().reverse().map((v) => '<li style="padding:8px 4px"><b>Version ' + v.v + "</b>, " + esc(counts(v.rules).toLowerCase()) + '<div class="small soft">' + esc((v.note ? v.note + ". " : "") + "By " + person(v.by).name + ", approved by " + person(v.approved_by).name) + "</div></li>").join("") + "</ol>";
      h += '<details style="margin-top:12px"><summary>The corrections behind version 2</summary>' + V.corrections.filter((c) => c.verdict === "corrected").map((c) => '<p class="note"><b>' + esc(c.question) + "</b>: " + esc(person(c.by).name) + " added " + esc(c.added.map((x) => x.join(" = ")).join(", ")) + ". " + num(c.before, "money") + " became " + num(c.after, "money") + ".</p>").join("") + "</details></section>";
    }
    return h + '<details class="sec"><summary>SQL</summary><pre style="margin-top:8px">' + esc(m.sql) + "</pre></details>";
  }
  function editor() {
    const e = mt.edit, x = mt.impact;
    let h = "<h2>Change what Net revenue counts</h2>" + '<fieldset style="margin-top:12px"><legend class="soft">Orders that count</legend>' + mt.all.statuses.map((s) => '<label class="chk"><input type="checkbox" id="st-' + esc(s) + '" data-status="' + esc(s) + '"' + (e.statuses.includes(s) ? " checked" : "") + "> " + esc(cap(s)) + "</label>").join("") + "</fieldset>";
    h += '<div class="form" style="margin:12px 0 16px">' + ["channel", "category", "segment"].map((d) => '<label class="f">Leave out ' + d + '<select id="lv-' + d + '" data-leave="' + d + '"><option value="">None</option>' + B.members[d].map((m) => "<option" + ((e.exclude[d] || [])[0] === m ? " selected" : "") + ">" + esc(m) + "</option>").join("") + "</select></label>").join("") + "</div>";
    h += '<div class="row"><button class="btn' + (x ? "" : " main") + '" data-do="impact"' + (e.statuses.length ? "" : " disabled") + '>Show what would change</button><button class="btn" data-do="noedit">Cancel</button></div>';
    if (x === "wait") return h + U.waiting();
    if (x && x.why) return h + '<p class="note bad" role="alert">' + esc(cap(x.why)) + ".</p>";
    if (x) h += '<div class="sec"><label class="f" style="margin:0 0 12px">Why<input type="text" id="note" maxlength="200" value="' + esc(mt.note) + '"></label><button class="btn main" data-do="propose">Propose version ' + x.to + '</button><div style="margin-top:24px">' + impactTable(x) + "</div></div>";
    return h;
  }
  const impactTable = (x) => table([x.period, ">Version " + x.from, ">Version " + x.to, ">Change"], x.rows.filter((r) => !r.refused && r.change).map((r) => "<tr><td>" + (r.saved ? "On the board: " : "") + esc(r.title) + '</td><td class="r">' + num(r.before, r.unit) + '</td><td class="r"><b>' + num(r.after, r.unit) + '</b></td><td class="r">' + delta(r.change, r.unit) + "</td></tr>"));
  function proposal(c) {
    const own = c.by === S().me, other = c.by === "ravi" ? "marco" : "ravi";
    return '<section class="fail" style="max-width:none;margin-bottom:32px;border-color:var(--ink)"><h2>Version ' + c.v + " of Net revenue is waiting for approval</h2><p>" + esc(person(c.by).name) + " proposes to count " + esc(counts(c.rules).toLowerCase()) + "." + (c.note ? " " + esc(c.note) + "." : "") + "</p>" +
      '<div class="row">' + (!U.can("metrics.approve") ? '<span class="soft">Finance and analysts decide on this.</span>' : own ? '<span class="soft">Someone else has to approve your change.</span><button class="btn main" data-do="be" data-v="' + other + '">Open as ' + esc(person(other).name) + '</button><button class="btn" data-do="reject">Withdraw</button>' : '<button class="btn main" data-do="approve">Approve</button><button class="btn" data-do="reject">Reject</button>') + "</div>" + (U.can("metrics.approve") ? '<div style="width:100%;max-width:720px;margin-top:8px">' + impactTable(c.impact) + "</div>" : "") + "</section>";
  }
  Object.assign(U.ACT, {
    pickmetric(b) { mt.sel = b.dataset.v; mt.edit = null; U.render(); if (matchMedia("(max-width:1100px)").matches) { const el = U.$(".panel"); el.scrollIntoView({ block: "start" }); el.focus({ preventScroll: true }); } },
    editmetric() { const r = mt.all.items.find((x) => x.id === "revenue").rules; mt.edit = { statuses: (r.statuses || mt.all.statuses).slice(), exclude: JSON.parse(JSON.stringify(r.exclude || {})) }; mt.impact = null; mt.note = ""; U.render(); },
    noedit() { mt.edit = mt.impact = null; U.render(); },
    impact() { mt.impact = "wait"; const specs = S().board.filter((b) => b.shared || b.owner === S().me).map((b) => b.spec); get(mt, async () => { mt.impact = await call("impact", { metric: "revenue", rules: mt.edit, specs }); }); },
    propose() { const x = mt.impact; S().changes.push({ v: x.to, from: x.from, rules: x.rules, by: S().me, note: mt.note.trim().replace(/\.$/, ""), impact: x, status: "proposed" }); U.log("metric.proposed", "Net revenue, version " + x.to); mt.edit = mt.impact = null; U.render(); U.$("#sheet").scrollTop = 0; },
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
      let h = '<div class="top"><h1>Access</h1><nav class="seg" aria-label="Access">' + link("", "Who sees what") + link("proof", "Compare roles") + link("sql", "SQL") + "</nav></div>";
      return h + (tab === "who" ? matrix() : tab === "proof" ? proof() : lab());
    },
    change(t) {
      if (t.id === "proofof") { ac.id = t.value; access.open(); }
      if (t.id === "sql") ac.sql = t.value;
      if (t.dataset.cls) { const s = S(), old = s.classes[t.dataset.cls]; s.classes[t.dataset.cls] = t.value; U.log("schema.classified", t.dataset.cls + ", " + t.value); U.render(); U.toast("Saved", () => { S().classes[t.dataset.cls] = old; }); }
    }
  };
  const ROLES = [["finance", "Marco, Ravi", "Finance"], ["sales", "Dana", "Sales"], ["south", "Priya", "South sales"]];
  function matrix() {
    let h = '<div class="scroll"><table class="mx"><thead><tr><th>Table</th>' + ROLES.map((r) => "<th><b>" + r[1] + '</b><div class="small">' + r[2] + "</div></th>").join("") + "</tr></thead><tbody>";
    D.schema.forEach((t) => {
      const fresh = S().load ? Object.keys(S().classes).filter((k) => k.split(".")[0] === t.table) : [];
      h += "<tr><td><b>" + t.table + '</b><div class="small soft">' + t.columns.map((c) => c.name).join(", ") + "</div></td>" + ROLES.map((r) => {
        const hid = t.columns.filter((c) => c.deny && c.deny[r[0]]).map((c) => c.name);
        if (t.status === "never" || hid.length === t.columns.length) return '<td class="no">Nothing</td>';
        const south = r[0] === "south" && t.table !== "products";
        return "<td>" + (south ? "<b>South rows only</b>" : "All rows") + (hid.length ? "<div>Not " + hid.join(" or ") + "</div>" : "") + "</td>";
      }).join("") + "</tr>";
      h += fresh.map((k) => {
        const c = S().classes[k];
        return '<tr class="sel"><td>' + k + (U.can("schema.classify") ? ' <select data-cls="' + k + '" aria-label="Class of ' + k + '">' + [["quarantined", "Held back"], ["allowed", "Open to all"], ["finance", "Finance only"], ["pii", "Personal data"]].map(([v, l]) => '<option value="' + v + '"' + (v === c ? " selected" : "") + ">" + l + "</option>").join("") + "</select>" : '<div class="small soft">New column' + (c === "quarantined" ? ", held back until Lena decides" : "") + "</div>") + "</td>" + ROLES.map((r) => c === "allowed" || c === "finance" && r[0] === "finance" ? "<td>Yes</td>" : '<td class="no">No</td>').join("") + "</tr>";
      }).join("");
    });
    return h + "</tbody></table></div>";
  }
  function proof() {
    if (!U.can("access.proof")) return U.denied("Comparing roles shows everyone's totals, so finance and analysts do it.", ["marco"]);
    let h = '<div class="form"><label class="f">Question<select id="proofof" style="width:560px;max-width:100%">' + S().board.map((b) => '<option value="' + b.id + '"' + (b.id === ac.id ? " selected" : "") + ">" + esc(b.title) + "</option>").join("") + "</select></label></div>";
    if (ac.error) return h + U.failed();
    if (!ac.proof) return h + U.waiting("Running it as each role");
    return h + table(["Role", "Rows it may read", ">Gets", "Checked"], ac.proof.roles.map((r) => "<tr><td><b>" + esc(r.name) + '</b><div class="small soft">' + esc(r.title) + "</div></td><td>" + (r.scope ? esc(r.scope) + " only" : "All") + '</td><td class="r">' + (r.kind === "answer" ? "<b>" + num(r.total, r.unit) + "</b>" : "Refused") + "</td><td>" + (r.kind !== "answer" ? "The query " + esc(r.why) + "." : r.matches === true ? "Equals the " + esc(r.scope) + " part of finance's answer, row by row." : r.matches === false ? '<b class="bad">Does not equal the ' + esc(r.scope) + " part of finance's answer.</b>" : "") + "</td></tr>"));
  }
  function lab() {
    if (!U.can("ask")) return U.denied("Admins run the service and can't query data.", ["marco", "dana"]);
    const o = ac.out, used = S().work[S().me] || 0;
    let h = '<div class="cols"><div><label class="f" for="sql">SQL, run as ' + esc(me().name) + '</label><textarea id="sql" rows="7" spellcheck="false" style="margin:4px 0 8px">' + esc(ac.sql || "SELECT r.name, COUNT(*) AS customers\nFROM customers c JOIN regions r ON r.id=c.region_id\nGROUP BY 1") + '</textarea><div class="row"><button class="btn main" data-do="run">Run</button><span class="small soft">' + (used ? esc(me().name) + " has used " + (100 * used / DAY).toFixed(1) + "% of today's share of the warehouse." : "") + "</span></div>";
    if (ac.error) h += '<div class="sec">' + U.failed() + "</div>";
    else if (o === "wait") h += U.waiting("Running");
    else if (o) {
      const r = o.result;
      h += '<div class="sec" role="status"><h2>' + (o.kind === "answer" ? r.rows.length + (r.truncated ? " rows shown, more were cut" : r.rows.length === 1 ? " row" : " rows") : o.kind === "refused" ? "Refused" : "It didn't run") + "</h2>" + (o.kind === "answer" ? '<p class="small soft">Used ' + Math.max(0.1, 100 * o.work / LIMIT).toFixed(1) + "% of what one query may do.</p>" : '<p class="note">' + esc(o.answer) + "</p>" + (o.kind === "refused" ? '<p class="note soft">' + esc(o.layer.name) + ". " + esc(o.layer.what) + "</p>" : "")) + "</div>";
      if (o.kind === "answer" && r.rows.length) h += '<div class="scroll" style="margin-top:12px"><table class="sheet"><tbody><tr class="names"><th class="n">1</th>' + r.columns.map((c) => "<td>" + esc(c) + "</td>").join("") + "</tr>" + r.rows.slice(0, 100).map((row, i) => '<tr><th class="n">' + (i + 2) + "</th>" + row.map((v) => '<td class="' + (typeof v === "number" ? "r" : "") + '">' + esc(typeof v === "number" ? v.toLocaleString("en-US", { maximumFractionDigits: 4 }) : v) + "</td>").join("") + "</tr>").join("") + "</tbody></table></div>";
    }
    return h + '</div><aside class="side"><section><h2>Ways around it to try</h2><ul class="list">' + attacks().map((a, i) => '<li><button data-do="attack" data-v="' + i + '">' + esc(a.name) + "</button></li>").join("") + "</ul></section></aside></div>";
  }
  function run() { ac.sql = U.$("#sql").value; ac.who = S().me; ac.out = "wait"; get(ac, async () => { ac.out = await call("sql", { sql: ac.sql }); }); }
  Object.assign(U.ACT, { run, attack(b) { U.$("#sql").value = attacks()[+b.dataset.v].sql; run(); U.$("#sheet").scrollTop = 0; } });

  /* ---------- Report */
  const KPI = { revenue: ["Net revenue", "money"], orders: ["Orders", "count"], aov: ["Average order", "money"], margin_pct: ["Gross margin", "pct"] };
  const day = (d) => +d.slice(8) + " " + U.when(d).split(" ")[1];
  const report = {
    open() { U.render(); },
    html() {
      const r = D.report, c = D.cuts[S().me], full = c.narrative === r.narrative;
      let h = '<div class="top"><div><h1>Week of ' + day(r.week[0]) + " to " + day(r.week[1]) + "</h1><p>" + esc(c.cut || "Sent on Monday at 07:00.") + "</p></div></div>";
      if (c.narrative) h += '<p class="lead">' + (full ? U.traced(c.narrative, r.provenance) : esc(c.narrative)) + '</p><p class="small soft" style="margin:-8px 0 24px">Sample text. Each number in it was checked against the tables below.</p>';
      if (c.kpis.length) h += table(["Company", ">This week", ">Week before", ">Change", ""], c.kpis.map((k) => "<tr" + (k.flag ? ' class="sel"' : "") + "><td>" + KPI[k.key][0] + '</td><td class="r"><b>' + num(k.now, KPI[k.key][1]) + '</b></td><td class="r">' + num(k.before, KPI[k.key][1]) + '</td><td class="r' + (k.change < 0 ? " bad" : "") + '">' + delta(k.change, KPI[k.key][1]) + "</td><td>" + (k.flag ? "Past its threshold" : "") + "</td></tr>"));
      const m = c.regions[0] && c.regions[0].margin_now != null;
      h += '<section class="sec">' + table(["Region", ">Net revenue"].concat(m ? [">Gross margin", ">Week before", ">Change", ""] : []), c.regions.map((x) => "<tr" + (x.flag ? ' class="sel"' : "") + "><td>" + esc(x.region) + '</td><td class="r"><b>' + num(x.revenue, "money") + "</b></td>" + (m ? '<td class="r">' + num(x.margin_now, "pct") + '</td><td class="r">' + num(x.margin_before, "pct") + '</td><td class="r' + (x.change < 0 ? " bad" : "") + '">' + delta(x.change, "pct") + "</td><td>" + (x.flag ? (x.margin_now < 35 ? "Below 35%" : "Moved 3 points or more") : "") + "</td>" : "") + "</tr>")) + "</section>";
      if (c.kpis.length) h += '<section class="sec"><h2>Net revenue by day</h2>' + U.plot({ points: r.daily.map(([d, v]) => ({ name: day(d), v })), unit: "money", h: 200, label: "Net revenue by day" }) + "</section>";
      return h;
    }
  };

  /* ---------- Admin */
  const TABS = [["activity", "Activity"], ["jobs", "Jobs"], ["integrations", "Integrations"], ["audit", "Audit"], ["checks", "Checks"], ["settings", "Settings"]];
  const OUT = { answer: "Answered", refused: "Refused", clarify: "Asked back" };
  const name = (id) => esc(person(id).name);
  const PAGES = {
    activity: () => table(["When", "Who", "Question", "Outcome"], V.answers.slice().reverse().map((a) => '<tr><td class="nw soft">' + esc(a.at) + "</td><td>" + name(a.user) + "</td><td>" + esc(a.question) + "</td><td>" + (OUT[a.kind] || esc(a.kind)) + (a.why ? '<div class="small soft">' + esc(cap(a.why)) + "</div>" : a.held ? '<div class="small soft">Draft held back: ' + esc(a.held) + "</div>" : a.verified_by ? '<div class="small soft">Query verified by ' + name(a.verified_by) + "</div>" : a.definition ? '<div class="small soft">Definition applied</div>' : "") + "</td></tr>")) +
      '<section class="sec"><h2>Sent</h2>' + table(["What", "To", "By"], V.deliveries.map((d) => "<tr><td>" + esc(d.what) + (d.cut ? '<div class="small soft">' + esc(d.cut) + "</div>" : "") + "</td><td>" + (D.people.some((p) => p.id === d.to) ? name(d.to) : esc(d.to)) + "</td><td>" + esc(cap(d.channel)) + "</td></tr>")) + "</section>",
    jobs: () => table(["Job", ">Done", ">After a retry", ">Dropped"], V.kinds.map((k) => "<tr><td>" + esc(k.kind) + '</td><td class="r">' + k.done + '</td><td class="r">' + k.retried + '</td><td class="r">' + k.dropped + "</td></tr>")) +
      '<section class="sec"><h2>Needed more than one try</h2>' + table(["When", "Job", ">Tries", "Ended", "Error"], V.notable.map((j) => '<tr><td class="nw soft">' + esc(j.at) + "</td><td>" + esc(j.kind) + '</td><td class="r">' + j.attempts + "</td><td>" + esc(cap(j.status)) + "</td><td>" + esc(j.error) + "</td></tr>")) + "</section>",
    integrations: () => table(["Service", "Mode", ">Calls", "Set up with"], V.integrations.map((i) => "<tr><td>" + esc(i.name) + "</td><td>" + (i.mode === "mock" ? "Simulated" : "Live") + '</td><td class="r">' + i.calls + "</td><td>" + (i.env.join(", ") || '<span class="soft">Nothing</span>') + "</td></tr>")) +
      '<section class="sec"><h2>Loads received</h2>' + table(["When", "Load", "Outcome"], V.webhook_log.map((x) => '<tr><td class="nw soft">' + esc(x.at) + "</td><td>" + esc(x.event_id || "Unknown") + "</td><td>" + esc(cap(x.outcome)) + (x.reason ? ", " + esc(x.reason) : "") + "</td></tr>")) + "</section>" +
      '<section class="sec"><h2>Webhooks sent</h2>' + table(["When", "Event", "To", "Result"], V.webhook_out.map((x) => '<tr><td class="nw soft">' + esc(x.at) + "</td><td>" + esc(x.event) + "</td><td>" + esc(x.url) + "</td><td>" + (x.ok ? "Delivered" : "Failed, retried") + "</td></tr>")) + "</section>" +
      '<section class="sec"><h2>API keys</h2>' + table(["Label", "Acts as", "Starts with", "State"], V.keys.map((k) => "<tr><td>" + esc(k.label) + "</td><td>" + name(k.user_id) + "</td><td>" + esc(k.prefix) + "</td><td>" + (k.revoked ? "Revoked" : "Active") + "</td></tr>")) + "</section>",
    audit: () => (S().log.length ? "<h2>In this browser</h2>" + table(["Who", "Action", "What"], S().log.map((e) => "<tr><td>" + name(e.who) + "</td><td>" + esc(e.action) + "</td><td>" + esc(e.target) + "</td></tr>")) + '<h2 style="margin-top:40px">The sample morning</h2>' : "") + '<p class="note" style="margin-bottom:16px">' + (V.verify.ok ? "The chain is intact: no entry was changed or removed." : "The chain is broken at entry " + V.verify.broken_at + ".") + "</p>" +
      table(["When", "Who", "Action", "What", "Hash"], V.audit.map((e) => '<tr><td class="nw soft">' + esc(e.at) + "</td><td>" + name(e.actor) + "</td><td>" + esc(e.action) + "</td><td>" + esc(e.target) + (e.detail && e.detail.why ? '<div class="small soft">' + esc([].concat(e.detail.why).join("; ")) + "</div>" : "") + '</td><td class="soft">' + esc(e.hash) + "</td></tr>")),
    checks: () => {
      const E = D.evals, mark = (ok) => ok ? "Passed" : '<b class="bad">Failed</b>', M = E.metric_layer;
      return "<h2>Metric layer against queries written by hand</h2>" + table(["Question", "Result"], M.known.map((k) => "<tr><td>" + esc(k.ask) + "</td><td>" + (k.match == null ? "Not comparable" : mark(k.match)) + "</td></tr>")) +
        '<section class="sec"><h2>Planted stories found by the explain trail</h2>' + table(["Question", "Expected", "Result"], M.trails.map((t) => "<tr><td>" + esc(t.ask) + "</td><td>" + esc(t.expected.join(", ")) + "</td><td>" + mark(t.found.join() === t.expected.join()) + "</td></tr>")) + "</section>" +
        '<section class="sec"><h2>Attacks on the guard</h2>' + table(["Attack", "As", "Stopped because the query"], E.attacks.map((a) => [a, "finance"]).concat(E.row_attacks.map((a) => [a, "south"])).map(([a, r]) => "<tr><td>" + esc(a.name) + "</td><td>" + (r === "south" ? "Priya" : "Marco") + "</td><td>" + (a.blocked ? esc(a.why) : mark(false)) + "</td></tr>")) + "</section>" +
        '<section class="sec"><h2>Sample queries against the same answers</h2>' + table(["Question", "Result"], E.known_answers.map((k) => "<tr><td>" + esc(k.ask) + "</td><td>" + (k.match ? "Matches" : k.expected_wrong ? "Wrong on purpose: " + esc(k.why) : mark(false)) + "</td></tr>")) + "</section>";
    },
    settings: () => '<div class="scroll"><table class="mx"><thead><tr><th>Permission</th>' + ["Finance", "Sales", "Analyst", "Admin"].map((r) => "<th>" + r + "</th>").join("") + "</tr></thead><tbody>" + perms().map((p) => "<tr><td>" + esc(p).replace(".", ".<wbr>") + "</td>" + ["Finance", "Sales", "Analyst", "Admin"].map((r) => D.people.find((x) => x.role === r).can.includes(p) ? "<td>Yes</td>" : '<td class="no">No</td>').join("") + "</tr>").join("") + "</tbody></table></div>" +
      '<section class="sec"><h2>Limits and schedule</h2>' + table(["Setting", "Value", "Allowed"], Object.keys(V.settings).map((k) => "<tr><td>" + esc(cap(k.replace(/_/g, " "))) + "</td><td>" + esc(k === "report_recipients" ? V.settings[k].map((r) => person(r[0]).name + " by " + r[1]).join(", ") : typeof V.settings[k] === "number" ? V.settings[k].toLocaleString("en-US") : V.settings[k]) + '</td><td class="soft">' + (V.settings_ranges[k] ? V.settings_ranges[k].map((x) => x.toLocaleString("en-US")).join(" to ") : "") + "</td></tr>")) + "</section>" +
      '<section class="sec"><button class="btn" data-do="reset">Reset the demo</button></section>'
  };
  const perms = () => [...new Set(D.people.flatMap((p) => p.can))].sort();
  U.ACT.reset = () => U.reset();
  const admin = {
    open() { U.render(); },
    html() {
      const at = TABS.some((t) => t[0] === U.view().sub) ? U.view().sub : "activity";
      return '<div class="top"><h1>Admin</h1><nav class="seg" aria-label="Admin">' + TABS.map(([v, t]) => '<a href="#/admin/' + v + '"' + (v === at ? ' aria-current="page"' : "") + ">" + t + "</a>").join("") + "</nav></div>" +
        (at === "checks" || U.can("ops.read") ? PAGES[at]() : U.denied("Analysts and admins run the service.", ["ravi", "lena"]));
    }
  };
  return { board, metrics, access, report, admin };
};
