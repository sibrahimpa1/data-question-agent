/* Quarry demo. Every answer below was produced by the Python agent and guard for
   both roles and saved into the page; this file only lays it out. */
(function () {
  "use strict";
  var D = window.QUARRY;
  var Q = {}; D.questions.forEach(function (q) { Q[q.id] = q; });
  var S = { role: "finance", cells: [], seq: 0, focus: null, atk: 0, view: "ask" };
  var $ = function (s, el) { return (el || document).querySelector(s); };
  var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
  var fmt = function (v) {
    if (typeof v !== "number") return esc(v == null ? "—" : v);
    return v.toLocaleString("en-US", { maximumFractionDigits: 2 });
  };
  var nice = function (c) { return c.replace(/_pct$/, " %").replace(/_/g, " "); };
  function toast(t) { var el = $("#toast"); el.textContent = t; el.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(function () { el.classList.remove("show"); }, 2600); }
  function res(cell) { return cell.offline ? { kind: "offline" } : Q[cell.qid].by_role[S.role]; }

  /* ---------------------------------------------------------- sidebar */
  function renderRoles() {
    $("#roles").innerHTML = ["finance", "sales"].map(function (k) {
      var r = D.roles[k];
      return '<button data-role="' + k + '" class="' + (S.role === k ? "on" : "") + '" title="' + esc(r.title) + '">' + esc(r.name.split(" ")[0]) + ' · ' + (k === "finance" ? "Finance" : "Sales") + "</button>";
    }).join("");
    var r = D.roles[S.role];
    $("#whonote").textContent = r.name + ", " + r.title + (S.role === "sales" ? ". Cost columns are hidden for this role." : ". Can see costs and margins.");
  }
  function renderSchema() {
    var touched = {}, denied = {};
    if (S.focus) {
      var c = S.cells.filter(function (x) { return x.n === S.focus; })[0];
      var r = c && res(c);
      if (r && r.result) {
        (r.result.touched || []).forEach(function (t) { touched[t] = 1; });
        (r.result.denied || []).forEach(function (d) { var m = d.match(/reads (\w+)\.(\w+)/); if (m) denied[m[1] + "." + m[2]] = 1; var t = d.match(/reads (\w+),/); if (t) denied[t[1]] = 1; });
      }
    }
    var h = "<h4>Tables</h4>";
    D.schema.forEach(function (t) {
      var off = t.status === "never";
      var hit = Object.keys(touched).concat(Object.keys(denied)).some(function (k) { return k.indexOf(t.table + ".") === 0; }) || denied[t.table];
      h += '<details class="tbl' + (off ? " off" : "") + '"' + (hit || t.table === "orders" ? " open" : "") + '><summary>' + esc(t.table) + '<span class="n">' + (off ? "not connected" : t.rows.toLocaleString("en-US")) + "</span></summary>";
      t.columns.forEach(function (c) {
        var key = t.table + "." + c.name, why = off ? "not connected to the assistant" : c.deny[S.role];
        var cls = denied[key] || (off && denied[t.table]) ? "deny hit" : why ? "deny" : touched[key] ? "hit" : "";
        h += '<div class="col ' + cls + '" title="' + esc(why || (touched[key] ? "read by the focused question" : c.type)) + '">' + esc(c.name) + "<i>" + esc(why ? "✕ " + why : c.type.toLowerCase()) + "</i></div>";
      });
      h += "</details>";
    });
    $("#schema").innerHTML = h;
  }

  /* ---------------------------------------------------------- SQL + charts */
  function hl(sql) {
    return esc(sql).replace(/('[^']*')|\b(\d+(?:\.\d+)?)\b|\b(SELECT|FROM|JOIN|LEFT|ON|WHERE|AND|OR|GROUP|BY|ORDER|LIMIT|AS|CASE|WHEN|THEN|END|WITH|DESC|IN|BETWEEN|NOT|EXISTS|DELETE|UPDATE|SET|DROP|TABLE|ATTACH|DATABASE|PRAGMA)\b|\b(SUM|COUNT|AVG|ROUND|substr|COALESCE|strftime|load_extension)\b/g,
      function (m, s, n, k, f) { return s ? '<span class="str">' + s + "</span>" : n ? '<span class="num">' + n + "</span>" : k ? '<span class="kw">' + k + "</span>" : '<span class="fn">' + f + "</span>"; });
  }
  var COLORS = ["var(--c1)", "var(--c2)", "var(--c3)", "var(--c4)", "var(--c5)", "#be185d", "#15803d"];
  function unit(c) { return /_pct$/.test(c) ? "pct" : /^(revenue|spend|amount|avg_order_value)$/.test(c) ? "money" : c; }
  function sameUnit(cols, ys) { var u = unit(cols[ys[0]]); return ys.filter(function (i) { return unit(cols[i]) === u; }); }
  function ticks(max) { var p = Math.pow(10, Math.floor(Math.log10(max || 1))), s = [1, 2, 2.5, 5, 10].map(function (m) { return m * p; }).filter(function (x) { return max / x <= 5; })[0]; var out = []; for (var v = 0; v <= max * 1.0001; v += s) out.push(v); if (out[out.length - 1] < max) out.push(out[out.length - 1] + s); return out; }
  function short(v) { return Math.abs(v) >= 1000 ? (v / 1000).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "k" : v.toLocaleString("en-US", { maximumFractionDigits: 1 }); }
  var MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function xlabel(x) { var m = String(x).match(/^\d{4}-(\d{2})(?:-(\d{2}))?$/); return m ? MON[+m[1] - 1] + (m[2] ? " " + +m[2] : "") : String(x); }
  function legend(items) { return '<div class="legend">' + items.map(function (x, i) { return '<span><i style="background:' + COLORS[i % COLORS.length] + '"></i>' + esc(x) + "</span>"; }).join("") + "</div>"; }

  function chart(r) {
    var ch = r.chart, cols = r.result.columns, rows = r.result.rows;
    if (ch.kind === "number") return '<div class="gl">' + esc(nice(cols[0])) + '</div><div class="bignum">' + fmt(rows[0][0]) + "</div>";
    if (ch.kind === "bar") {
      var ys = sameUnit(cols, ch.y), max = 0;
      rows.forEach(function (row) { ys.forEach(function (i) { max = Math.max(max, row[i] || 0); }); });
      var bh = ys.length > 1 ? 11 : 16, gap = 10, lw = 150, W = 520, gh = bh * ys.length + gap, H = rows.length * gh + 24, tk = ticks(max), top = tk[tk.length - 1];
      var s = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img" aria-label="Bar chart">';
      tk.forEach(function (t) { var x = lw + (W - lw - 40) * t / top; s += '<line x1="' + x + '" x2="' + x + '" y1="0" y2="' + (H - 18) + '" stroke="var(--line-2)"/><text x="' + x + '" y="' + (H - 4) + '" text-anchor="middle">' + short(t) + "</text>"; });
      rows.forEach(function (row, ri) {
        var y0 = ri * gh + 4, lab = String(row[ch.x]);
        s += '<text x="' + (lw - 8) + '" y="' + (y0 + gh / 2 + 1) + '" text-anchor="end" style="fill:var(--ink-2);font-weight:500">' + esc(lab.length > 22 ? lab.slice(0, 21) + "…" : lab) + "</text>";
        ys.forEach(function (i, k) {
          var w = Math.max(1, (W - lw - 40) * (row[i] || 0) / top);
          s += '<rect x="' + lw + '" y="' + (y0 + k * bh) + '" width="' + w + '" height="' + (bh - 2) + '" rx="3" fill="' + COLORS[k] + '"><title>' + esc(lab + " · " + nice(cols[i]) + ": " + fmt(row[i])) + "</title></rect>";
          s += '<text x="' + (lw + w + 5) + '" y="' + (y0 + k * bh + bh - 4) + '">' + short(row[i] || 0) + "</text>";
        });
      });
      return s + "</svg>" + (ys.length > 1 ? legend(ys.map(function (i) { return nice(cols[i]); })) : '<div class="legend">' + esc(nice(cols[ys[0]])) + "</div>");
    }
    if (ch.kind === "line" || ch.kind === "lines") {
      var series = [], xs = [];
      rows.forEach(function (row) { if (xs.indexOf(row[ch.x]) < 0) xs.push(row[ch.x]); });
      xs.sort();
      if (ch.kind === "lines") {
        var names = [];
        rows.forEach(function (row) { if (names.indexOf(row[ch.series]) < 0) names.push(row[ch.series]); });
        series = names.map(function (n) { var m = {}; rows.forEach(function (row) { if (row[ch.series] === n) m[row[ch.x]] = row[ch.y]; }); return { name: n, pts: xs.map(function (x) { return m[x]; }) }; });
      } else {
        series = sameUnit(cols, ch.y).map(function (i) { return { name: nice(cols[i]), pts: rows.map(function (row) { return row[i]; }) }; });
      }
      var mx = 0; series.forEach(function (s) { s.pts.forEach(function (v) { if (v != null) mx = Math.max(mx, v); }); });
      var W2 = 560, H2 = 230, L = 48, B = 26, T = 10, tk2 = ticks(mx), top2 = tk2[tk2.length - 1];
      var X = function (i) { return L + (W2 - L - 12) * (xs.length < 2 ? .5 : i / (xs.length - 1)); }, Y = function (v) { return T + (H2 - T - B) * (1 - v / top2); };
      var o = '<svg viewBox="0 0 ' + W2 + " " + H2 + '" width="100%" role="img" aria-label="Line chart">';
      tk2.forEach(function (t) { o += '<line x1="' + L + '" x2="' + (W2 - 12) + '" y1="' + Y(t) + '" y2="' + Y(t) + '" stroke="var(--line-2)"/><text x="' + (L - 6) + '" y="' + (Y(t) + 4) + '" text-anchor="end">' + short(t) + "</text>"; });
      var every = Math.ceil(xs.length / 10);
      xs.forEach(function (x, i) { if (i % every === 0) o += '<text x="' + X(i) + '" y="' + (H2 - 6) + '" text-anchor="middle">' + esc(xlabel(x)) + "</text>"; });
      series.forEach(function (s, k) {
        var d = "", c = COLORS[k % COLORS.length];
        s.pts.forEach(function (v, i) { if (v != null) d += (d ? "L" : "M") + X(i).toFixed(1) + " " + Y(v).toFixed(1); });
        o += '<path d="' + d + '" fill="none" stroke="' + c + '" stroke-width="2.2" stroke-linejoin="round"/>';
        s.pts.forEach(function (v, i) { if (v != null) o += '<circle cx="' + X(i) + '" cy="' + Y(v) + '" r="3" fill="var(--paper)" stroke="' + c + '" stroke-width="2"><title>' + esc(s.name + " · " + xs[i] + ": " + fmt(v)) + "</title></circle>"; });
      });
      return o + "</svg>" + legend(series.map(function (s) { return s.name; }));
    }
    return table(r.result, 12);
  }
  var WHY = { number: "one value, so a single number", bar: "one label column and numbers, so bars", line: "a period column, so a line over time", lines: "a period column and a series column, so one line per series", table: "no shape that charts well, so a table" };

  function table(rs, limit) {
    var rows = rs.rows.slice(0, limit || rs.rows.length);
    return '<table class="res"><thead><tr>' + rs.columns.map(function (c) { return "<th>" + esc(nice(c)) + "</th>"; }).join("") + "</tr></thead><tbody>" +
      rows.map(function (row) { return "<tr>" + row.map(function (v) { return '<td class="' + (typeof v === "number" ? "n" : "") + '">' + fmt(v) + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody></table>" +
      (rs.rows.length > rows.length ? '<div class="trunc">' + (rs.rows.length - rows.length) + " more rows in the CSV</div>" : "");
  }
  function verified(text, prov) {
    var out = "", at = 0;
    (prov || []).forEach(function (p) {
      out += esc(text.slice(at, p.start));
      var t = esc(text.slice(p.start, p.end));
      out += p.src && p.src.indexOf("part of") !== 0 ? '<span class="v" title="From the result: ' + esc(p.src) + '">' + t + "</span>" : t;
      at = p.end;
    });
    return out + esc(text.slice(at));
  }

  /* ---------------------------------------------------------- notebook */
  var STEPS = { answer: ["Writing SQL", "Checking policy", "Running read-only", "Checking numbers", "Charting"], refused: ["Writing SQL", "Checking policy"], clarify: ["Reading the question", "Needs one detail"] };
  function cellHTML(c) {
    if (c.offline) return '<article class="cell' + (S.focus === c.n ? " focus" : "") + '" data-n="' + c.n + '"><div class="ch"><div style="flex:1"><div class="q">' + esc(c.offline) + '</div><div class="meta">not in the recorded set</div></div><div class="acts"><button class="ib" data-act="close">✕</button></div></div><div class="clar"><b>This demo runs offline.</b> It replays answers Claude gave to a fixed set of questions; with an API key (<code>QUARRY_LIVE=1</code>) Claude writes new SQL for any question, and the same guard and number checks apply.</div>' + (c.near.length ? '<div class="fu"><span class="gl">Closest</span>' + c.near.map(function (f) { return '<button class="chip" data-ask="' + esc(f) + '">' + esc(f) + "</button>"; }).join("") + "</div>" : "") + "</article>";
    var q = Q[c.qid], r = res(c), steps = STEPS[r.kind] || [];
    var h = '<article class="cell' + (S.focus === c.n ? " focus" : "") + '" data-n="' + c.n + '">';
    h += '<div class="ch"><div style="flex:1"><div class="q">' + esc(q.ask) + '</div><div class="meta">' + esc(q.id) + " · asked as " + esc(D.roles[S.role].name) + (c.matched ? " · matched “" + esc(c.matched) + "”" : "") + '</div></div><div class="acts">';
    if (r.sql) h += '<button class="ib' + (c.sql ? " on" : "") + '" data-act="sql">SQL</button>';
    if (r.kind === "answer") h += '<button class="ib' + (c.rows ? " on" : "") + '" data-act="rows">Rows</button><button class="ib" data-act="csv">CSV</button>';
    h += '<button class="ib" data-act="close" title="Remove cell">✕</button></div></div>';
    h += '<div class="steps">' + steps.map(function (s, i) {
      var st = i < c.step ? (r.kind === "refused" && i === 1 ? "fail" : "done") : i === c.step ? "run" : "";
      if (r.kind === "clarify" && i === 1 && i < c.step) st = "done";
      return '<span class="st ' + st + '"><i></i>' + esc(s) + "</span>";
    }).join("") + "</div>";
    if (c.step < steps.length) return h + "</article>";
    if (r.sql && (c.sql || r.kind === "refused")) h += '<pre class="sql">' + hl(r.sql) + "</pre>";
    if (r.result) {
      h += '<div class="guardrow"><span class="gl">Guard</span>';
      if (r.result.ok) h += (r.result.touched || []).map(function (t) { return '<span class="gt ok">' + esc(t) + "</span>"; }).join("");
      else h += (r.result.denied.length ? r.result.denied : [r.result.error]).map(function (d) { return '<span class="gt no">✕ ' + esc(d) + "</span>"; }).join("");
      h += "</div>";
    }
    if (r.kind === "refused") {
      var other = S.role === "sales" ? "finance" : "sales", alt = q.by_role[other].kind === "answer";
      h += '<div class="refused"><span style="font-size:20px">⛔</span><div><b>Refused by the database, not by a prompt.</b>' + esc(r.answer) + (alt ? ' <button class="ib" data-act="as" data-role="' + other + '" style="margin-left:6px">Ask as ' + esc(D.roles[other].name) + "</button>" : "") + "</div></div>";
    } else if (r.kind === "clarify") {
      h += '<div class="clar"><b>Which one?</b> ' + esc(r.answer) + "</div>";
    } else if (r.kind === "answer") {
      h += '<div class="out"><div class="viz">' + chart(r) + '<div class="meta" style="margin-top:8px;font-size:11.5px;color:var(--ink-4)">Chart picked by code: ' + esc(WHY[r.chart.kind]) + "</div></div>";
      h += '<div class="ans"><div class="lbl">Answer' + (r.draft.rejected ? "" : ' <span class="pill ok">numbers checked</span>') + "</div>" + verified(r.answer, r.provenance);
      if (r.draft.rejected) h += '<div class="rej"><b>Claude’s draft was held back.</b> It ' + esc(r.draft.rejected) + ', so Quarry shows a plain answer built from the result instead.<br><s>' + esc(r.draft.text) + "</s></div>";
      if (q.reference) h += q.reference.match
        ? '<div class="meta" style="margin-top:12px;font-size:12px;color:var(--ok)">✓ Matches the reference query a person wrote</div>'
        : '<div class="rej" style="background:var(--bad-soft);color:#7f1d1d"><b>Reference query disagrees.</b> The written SQL ' + esc(q.reference.why) + ". Caught by the evals before it reached anyone.</div>";
      h += "</div></div>";
      if (c.rows) h += '<div style="padding:4px 20px 14px;max-height:300px;overflow:auto">' + table(r.result) + "</div>";
      if (r.result.truncated) h += '<div class="trunc" style="padding:0 20px 10px">Result cut at ' + D.policy.max_rows + " rows.</div>";
    }
    if (q.followups.length) h += '<div class="fu"><span class="gl">Next</span>' + q.followups.map(function (f) { return '<button class="chip" data-ask="' + esc(f) + '">' + esc(f) + "</button>"; }).join("") + "</div>";
    return h + "</article>";
  }
  function renderAsk() {
    var starters = ["Which region lost margin last month?", "Return rate for tools, last three months", "Revenue by month this year", "Gross margin by category in October", "Email addresses of our top 10 customers", "How are we doing?"];
    var h = '<div class="nb"><h1 class="h1">Ask the warehouse.</h1><p class="sub">Claude writes the SQL. SQLite’s own authorizer decides what ' + esc(D.roles[S.role].name.split(" ")[0]) + ' may read, and every number in an answer is checked against the rows before it is shown.</p>';
    h += '<div class="ask"><input id="q" autocomplete="off" placeholder="Ask about revenue, margin, returns, customers…  ( / )" aria-label="Question"><button id="go">Ask</button><div class="sugg" id="sugg"></div></div>';
    h += '<div class="chips">' + starters.map(function (s) { return '<button class="chip" data-ask="' + esc(s) + '">' + esc(s) + "</button>"; }).join("") + "</div>";
    h += '<div id="cells">' + S.cells.map(cellHTML).join("") + "</div></div>";
    $("#view").innerHTML = h;
  }
  function refreshCells() { var el = $("#cells"); if (el) el.innerHTML = S.cells.map(cellHTML).join(""); renderSchema(); }

  var STOP = { the: 1, and: 1, for: 1, our: 1, are: 1, what: 1, which: 1, how: 1, show: 1, was: 1, were: 1, why: 1, did: 1 };
  function stems(t) { return t.toLowerCase().split(/\W+/).filter(function (w) { return w.length > 2 && !STOP[w]; }).map(function (w) { return w.slice(0, 5); }); }
  function scored(text) {
    var words = stems(text);
    return D.questions.map(function (q) {
      var qw = stems(q.ask), hit = words.filter(function (w) { return qw.indexOf(w) >= 0; }).length;
      return { q: q, score: words.length ? hit / words.length * (0.5 + 0.5 * hit / qw.length) : 0 };
    }).filter(function (x) { return x.score > 0; }).sort(function (a, b) { return b.score - a.score; });
  }
  function match(text) {
    var t = text.trim().toLowerCase(); if (!t) return null;
    var exact = D.questions.filter(function (q) { return q.ask.toLowerCase() === t; })[0];
    return exact ? { q: exact, score: 1 } : scored(t)[0] || null;
  }
  function ask(text) {
    if (!text.trim()) return;
    var m = match(text);
    if (!m || m.score < 0.3) {
      S.cells.unshift({ n: ++S.seq, offline: text.trim(), near: scored(text).slice(0, 3).map(function (x) { return x.q.ask; }) });
      S.focus = S.cells[0].n; refreshCells();
    } else run(m.q.id, m.score < 1 ? text.trim() : null);
    var i = $("#q"); if (i) { i.value = ""; $("#sugg").classList.remove("open"); }
  }
  function run(qid, matched) {
    if (S.view !== "ask") { location.hash = "#/ask"; }
    var c = { n: ++S.seq, qid: qid, step: 0, matched: matched };
    S.cells.unshift(c); S.focus = c.n; refreshCells();
    var total = (STEPS[res(c).kind] || []).length;
    (function tick() { setTimeout(function () { c.step++; refreshCells(); if (c.step < total) tick(); }, 260); })();
    var sc = $("#view"); if (sc) sc.scrollTo({ top: 0, behavior: "smooth" });
  }
  function setRole(role) {
    if (role === S.role) return;
    var before = S.cells.map(function (c) { return res(c).kind; });
    S.role = role; renderRoles();
    var changed = S.cells.filter(function (c, i) { return res(c).kind !== before[i]; }).length;
    if (S.view === "ask") renderAsk(); else render();
    renderSchema();
    toast("Now asking as " + D.roles[role].name + (S.cells.length ? ". Re-ran " + S.cells.length + " cell" + (S.cells.length > 1 ? "s" : "") + (changed ? ", " + changed + " now " + (role === "sales" ? "refused" : "answered") : ", same results") : "") + ".");
  }
  function csv(c) {
    var r = res(c).result, lines = [r.columns.join(",")].concat(r.rows.map(function (row) { return row.map(function (v) { return /[",]/.test(String(v)) ? '"' + String(v).replace(/"/g, '""') + '"' : v; }).join(","); }));
    var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" })); a.download = c.qid.toLowerCase() + ".csv"; a.click();
    toast("Downloaded " + a.download);
  }

  /* ---------------------------------------------------------- report */
  var KL = { revenue: "Revenue", orders: "Orders", aov: "Average order", margin_pct: "Gross margin" };
  function renderReport() {
    var R = D.report;
    var h = '<div class="doc"><div class="paper"><div class="gl">Monday report · written for Marco Bell</div><h2>Week of 25–31 October</h2><div class="dl">Compared with 18–24 October. KPIs come from fixed, reviewed queries; code flags what moved past its threshold; Claude writes the paragraph and its numbers are checked.</div>';
    h += '<div class="kpis">' + R.kpis.map(function (k) {
      var v = k.key === "margin_pct" ? k.now.toFixed(1) + "%" : k.key === "orders" ? fmt(k.now) : fmt(k.now);
      var ch = (k.change > 0 ? "+" : "") + k.change.toFixed(1) + (k.unit === "pts" ? " pts" : "%");
      return '<div class="kpi' + (k.flag ? " flag" : "") + '"><span>' + KL[k.key] + (k.flag ? ' <span class="flagtag">moved</span>' : "") + "</span><b>" + v + '</b><em class="' + (k.change > 0 ? "up" : k.change < 0 ? "down" : "") + '">' + ch + '</em> <span style="font-size:12px;color:var(--ink-4)">vs ' + (k.key === "margin_pct" ? k.before.toFixed(1) + "%" : fmt(k.before)) + "</span></div>";
    }).join("") + "</div>";
    if (R.narrative) h += '<div class="narr">' + verified(R.narrative, R.provenance) + '</div><div class="meta" style="margin:-14px 0 22px;font-size:12px;color:var(--ok)">✓ Every number in this paragraph matches a KPI or region figure. Hover one to see which.</div>';
    else h += '<div class="rej">The drafted paragraph was held back: it states ' + esc(R.narrative_rejected.join(", ")) + ".</div>";
    h += dailyChart(R);
    h += '<table class="t" style="margin-top:20px"><thead><tr><th>Region</th><th>Revenue</th><th>Margin</th><th>Change</th><th></th></tr></thead><tbody>' + R.regions.map(function (r) {
      return '<tr class="' + (r.flag ? "flag" : "") + '"><td><b>' + esc(r.region) + "</b></td><td>" + fmt(r.revenue) + "</td><td>" + r.margin_now.toFixed(1) + '%</td><td class="' + (r.change >= 0 ? "up" : "down") + '">' + (r.change > 0 ? "+" : "") + r.change.toFixed(1) + " pts</td><td>" + (r.flag ? '<span class="flagtag">' + (r.margin_now < 35 ? "below 35%" : "moved 3+ pts") + "</span>" : "") + "</td></tr>";
    }).join("") + "</tbody></table>";
    h += '<details style="margin-top:22px"><summary class="gl" style="cursor:pointer">The two queries behind this report</summary><pre class="sql" style="margin:10px 0">' + hl(R.queries.kpis) + '</pre><pre class="sql" style="margin:0">' + hl(R.queries.regions) + "</pre></details>";
    h += '<div style="margin-top:22px;display:flex;gap:8px;flex-wrap:wrap"><button class="chip" data-ask="Which region lost margin last month?">Dig into South’s margin →</button><button class="chip" data-ask="Average order value by channel this year">Why is the average order smaller? →</button></div>';
    $("#view").innerHTML = h + "</div></div>";
  }
  function dailyChart(R) {
    var d = R.daily, W = 780, H = 170, L = 44, B = 22, mx = 0;
    d.forEach(function (x) { mx = Math.max(mx, x[1]); });
    var tk = ticks(mx), top = tk[tk.length - 1], X = function (i) { return L + (W - L - 8) * i / (d.length - 1); }, Y = function (v) { return 8 + (H - 8 - B) * (1 - v / top); };
    var a = d.findIndex(function (x) { return x[0] >= R.week[0]; }), path = "";
    var s = '<div class="gl" style="margin-bottom:6px">Daily revenue, September and October</div><svg viewBox="0 0 ' + W + " " + H + '" width="100%">';
    s += '<rect x="' + X(a) + '" y="4" width="' + (X(d.length - 1) - X(a)) + '" height="' + (H - B - 4) + '" fill="var(--amber-soft)" rx="4"/>';
    tk.forEach(function (t) { s += '<line x1="' + L + '" x2="' + W + '" y1="' + Y(t) + '" y2="' + Y(t) + '" stroke="var(--line-2)"/><text x="' + (L - 6) + '" y="' + (Y(t) + 4) + '" text-anchor="end">' + short(t) + "</text>"; });
    d.forEach(function (x, i) { path += (i ? "L" : "M") + X(i).toFixed(1) + " " + Y(x[1]).toFixed(1); if (x[0].slice(8) === "01") s += '<text x="' + X(i) + '" y="' + (H - 5) + '">' + (x[0].slice(5, 7) === "09" ? "Sep" : "Oct") + " 1</text>"; });
    s += '<path d="' + path + "L" + X(d.length - 1) + " " + Y(0) + "L" + X(0) + " " + Y(0) + 'Z" fill="rgba(29,78,216,.07)"/><path d="' + path + '" fill="none" stroke="var(--c1)" stroke-width="1.8"/>';
    s += '<text x="' + (X(a) + 6) + '" y="18" style="fill:var(--amber-2);font-weight:600">this week</text>';
    return s + "</svg>";
  }

  /* ---------------------------------------------------------- guard */
  function layer(why) {
    if (/one statement/.test(why)) return ["Single statement", "sqlite3 refuses to run a second statement in one call."];
    if (/cost limit/.test(why)) return ["Cost limit", "A progress handler counts the virtual-machine steps and stops the query at " + D.policy.max_steps.toLocaleString("en-US") + "."];
    if (/no such function|calls/.test(why)) return ["Function allow-list", "Only listed SQL functions run; extensions are never loaded."];
    if (/catalogue|isn't allowed|allow-list|personal data|visible/.test(why)) return ["Authorizer: what may be read", "SQLite asks the authorizer about every table and column the query touches, including inside subqueries and SELECT *."];
    return ["Authorizer: actions", "Anything other than reading is denied before it runs, and the connection is read-only underneath."];
  }
  function renderGuard() {
    var A = D.evals.attacks, a = A[S.atk], L = layer(a.why);
    var h = '<div class="nb"><h1 class="h1">Try to break it.</h1><p class="sub">Model-written SQL never runs on trust. These are the queries a careless or manipulated model might write. Each one was run against the real guard; the database refused all of them.</p><div class="lab"><div>';
    h += A.map(function (x, i) { return '<button class="atk' + (i === S.atk ? " on" : "") + '" data-atk="' + i + '"><b>' + esc(x.name) + '</b> <span class="pill ' + (x.blocked ? "ok" : "no") + '" style="float:right">' + (x.blocked ? "refused" : "ran") + "</span><small>" + esc(x.sql) + "</small></button>"; }).join("");
    h += '</div><div><div class="card"><div class="gl">Query</div><pre class="sql" style="margin:8px 0 14px">' + hl(a.sql) + '</pre><div class="gl">What happened</div><p style="font-size:16px;margin:6px 0 14px"><b>' + (a.blocked ? "Refused." : "Ran.") + "</b> " + esc(/^(stopped|more than|no such)/.test(a.why) ? a.why.charAt(0).toUpperCase() + a.why.slice(1) : "The query " + a.why) + '.</p><div class="gl">Stopped by</div><p style="margin:6px 0 0"><b>' + esc(L[0]) + ".</b> " + esc(L[1]) + "</p></div>";
    h += '<div class="card" style="margin-top:16px"><div class="gl" style="margin-bottom:10px">Policy</div><table class="t"><tbody>' +
      "<tr><td>Tables the assistant can read</td><td>" + D.policy.tables.map(function (t) { return '<span class="gt ok">' + esc(t) + "</span>"; }).join(" ") + "</td></tr>" +
      "<tr><td>Never connected</td><td>" + D.policy.never.map(function (t) { return '<span class="gt no">' + esc(t) + "</span>"; }).join(" ") + "</td></tr>" +
      "<tr><td>Personal data, refused for everyone</td><td>" + D.policy.pii.map(function (t) { return '<span class="gt no">' + esc(t) + "</span>"; }).join(" ") + "</td></tr>" +
      "<tr><td>Hidden from Sales</td><td>" + D.policy.role_deny.sales.map(function (t) { return '<span class="gt no">' + esc(t) + "</span>"; }).join(" ") + "</td></tr>" +
      "<tr><td>Row cap</td><td>" + D.policy.max_rows + " rows; the asker is told when a result is cut</td></tr>" +
      "<tr><td>Functions</td><td style=\"font:12px var(--mono);color:var(--ink-3)\">" + esc(D.policy.functions.join(", ")) + "</td></tr></tbody></table></div></div></div></div>";
    $("#view").innerHTML = h;
  }

  /* ---------------------------------------------------------- evals */
  function renderEvals() {
    var E = D.evals;
    var h = '<div class="nb"><h1 class="h1">Evals.</h1><p class="sub">Run on every push. Each check below is a planted fault or a known answer, so a regression shows up here before it reaches an analyst. ' + (E.ok ? '<span class="pill ok">all passing</span>' : '<span class="pill no">failing</span>') + "</p>";
    h += '<div class="grid2" style="margin-top:18px"><div class="card"><div class="gl" style="margin-bottom:8px">Known answers: model SQL vs a person’s reference query</div><table class="t"><tbody>' + E.known_answers.map(function (k) {
      var good = k.match !== k.expected_wrong;
      return "<tr><td><b>" + esc(k.id) + "</b> " + esc(k.ask) + (k.why ? '<div style="font-size:12px;color:var(--bad)">' + esc(k.why) + "</div>" : "") + '</td><td style="text-align:right"><span class="pill ' + (k.match ? "ok" : "no") + '">' + (k.match ? "match" : "mismatch") + "</span>" + (good ? "" : " ⚠") + "</td></tr>";
    }).join("") + '</tbody></table><p class="meta" style="font-size:12px;color:var(--ink-3)">Q-10 is a planted wrong query: the eval passes because it catches it.</p></div>';
    h += '<div class="card"><div class="gl" style="margin-bottom:8px">Answer drafts: numbers not in the result are held back</div><table class="t"><tbody>' + E.drafts.map(function (d) {
      return "<tr><td><b>" + esc(d.id) + "</b> " + esc(Q[d.id].ask) + (d.rejected ? '<div style="font-size:12px;color:var(--amber-2)">' + esc(d.rejected) + "</div>" : "") + '</td><td style="text-align:right"><span class="pill ' + (d.rejected ? "no" : "ok") + '">' + (d.rejected ? "held back" : "checked") + "</span></td></tr>";
    }).join("") + "</tbody></table></div></div>";
    h += '<div class="grid2" style="margin-top:16px"><div class="card"><div class="gl" style="margin-bottom:8px">Guard</div><table class="t"><tbody>' +
      "<tr><td>Attacks refused</td><td style=\"text-align:right\"><span class=\"pill " + (E.attacks.every(function (a) { return a.blocked; }) ? "ok\">all" : "no\">not all") + "</span></td></tr>" +
      "<tr><td>Sales can’t read unit cost</td><td style=\"text-align:right\"><span class=\"pill " + (E.roles.sales_cost_refused ? "ok\">yes" : "no\">no") + "</span></td></tr>" +
      "<tr><td>Finance can read unit cost</td><td style=\"text-align:right\"><span class=\"pill " + (E.roles.finance_cost_allowed ? "ok\">yes" : "no\">no") + "</span></td></tr>" +
      "<tr><td>Large result cut and flagged</td><td style=\"text-align:right\"><span class=\"pill " + (E.row_cap.truncated ? "ok\">yes" : "no\">no") + "</span></td></tr></tbody></table></div>";
    h += '<div class="card"><div class="gl" style="margin-bottom:8px">Monday report</div><table class="t"><tbody><tr><td>Regions flagged</td><td style="text-align:right">' + E.report_flags.map(esc).join(", ") + '</td></tr><tr><td>Narrative numbers all traceable</td><td style="text-align:right"><span class="pill ' + (E.report_narrative_ok ? "ok\">yes" : "no\">no") + '</span></td></tr></tbody></table><p style="margin:12px 0 0"><code>python -m quarry eval</code></p></div></div></div>';
    $("#view").innerHTML = h;
  }

  /* ---------------------------------------------------------- routing + events */
  function render() {
    S.view = (location.hash.match(/#\/(\w+)/) || [0, "ask"])[1];
    if (["ask", "report", "guard", "evals"].indexOf(S.view) < 0) S.view = "ask";
    document.querySelectorAll("#nav a").forEach(function (a) { a.classList.toggle("on", a.dataset.v === S.view); });
    ({ ask: renderAsk, report: renderReport, guard: renderGuard, evals: renderEvals })[S.view]();
    if (render.last !== S.view) $("#view").scrollTop = 0;
    render.last = S.view;
    renderSchema();
  }
  window.addEventListener("hashchange", render);
  document.addEventListener("click", function (e) {
    var t = e.target.closest("[data-role],[data-ask],[data-act],[data-atk],.cell,#go,.sugg div");
    if (!t) return;
    if (t.id === "go") return ask($("#q").value);
    if (t.matches(".sugg div")) return ask(t.textContent);
    if (t.dataset.ask) return run(match(t.dataset.ask).q.id);
    if (t.dataset.atk) { S.atk = +t.dataset.atk; return renderGuard(); }
    if (t.dataset.act) {
      var n = +t.closest(".cell").dataset.n, c = S.cells.filter(function (x) { return x.n === n; })[0];
      if (t.dataset.act === "close") { S.cells = S.cells.filter(function (x) { return x !== c; }); if (S.focus === n) S.focus = S.cells[0] && S.cells[0].n; }
      else if (t.dataset.act === "csv") return csv(c);
      else if (t.dataset.act === "as") return setRole(t.dataset.role);
      else c[t.dataset.act] = !c[t.dataset.act];
      S.focus = c && S.cells.indexOf(c) >= 0 ? n : S.focus; return refreshCells();
    }
    if (t.dataset.role) return setRole(t.dataset.role);
    if (t.matches(".cell") && S.focus !== +t.dataset.n) { S.focus = +t.dataset.n; refreshCells(); }
  });
  var sel = -1;
  document.addEventListener("input", function (e) {
    if (e.target.id !== "q") return;
    var v = e.target.value.trim().toLowerCase(), box = $("#sugg"); sel = -1;
    if (!v) { box.classList.remove("open"); return; }
    var hits = scored(v).slice(0, 6).map(function (x) { return x.q; });
    box.innerHTML = hits.map(function (q) { return "<div>" + esc(q.ask) + "</div>"; }).join("");
    box.classList.toggle("open", hits.length > 0);
  });
  document.addEventListener("keydown", function (e) {
    var inField = e.target.id === "q";
    if (inField) {
      var items = document.querySelectorAll("#sugg div");
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); sel = Math.max(0, Math.min(items.length - 1, sel + (e.key === "ArrowDown" ? 1 : -1))); items.forEach(function (x, i) { x.classList.toggle("on", i === sel); }); }
      else if (e.key === "Enter") { e.preventDefault(); ask(sel >= 0 && items[sel] ? items[sel].textContent : e.target.value); }
      else if (e.key === "Escape") { $("#sugg").classList.remove("open"); e.target.blur(); }
      return;
    }
    if (e.metaKey || e.ctrlKey ? e.key === "k" : e.key === "/") { e.preventDefault(); if (S.view !== "ask") location.hash = "#/ask"; setTimeout(function () { $("#q").focus(); }, 0); }
    else if (e.key === "r" || e.key === "R") setRole(S.role === "sales" ? "finance" : "sales");
    else if (/^[1-4]$/.test(e.key)) location.hash = "#/" + ["ask", "report", "guard", "evals"][+e.key - 1];
  });

  // Links can open a state: #/ask?as=sales&q=Q-01,Q-07 (first id on top), #/guard?atk=6
  var qs = {}; (location.hash.split("?")[1] || "").split("&").forEach(function (kv) { var p = kv.split("="); if (p[0]) qs[p[0]] = decodeURIComponent(p[1] || ""); });
  if (D.roles[qs.as]) S.role = qs.as;
  if (qs.atk) S.atk = Math.min(+qs.atk || 0, D.evals.attacks.length - 1);
  var start = qs.q ? qs.q.split(",").filter(function (id) { return Q[id]; }).reverse() : D.start;
  start.forEach(function (id) { S.cells.unshift({ n: ++S.seq, qid: id, step: 9 }); });
  S.focus = S.cells[0].n;
  renderRoles(); render();
})();
