/* Pinboard, Review and the first-run tour. The data comes from the Python service run (quarry/service.py,
   demo_run): pins re-run on each warehouse load, Ravi's corrections, the definition code proposed from them
   and its what-if. Nothing here is computed in the browser except layout. */
window.QuarryDesk = (function () {
  "use strict";
  var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
  var num = function (v) { return typeof v === "number" ? v.toLocaleString("en-US", { maximumFractionDigits: 2 }) : esc(v == null ? "—" : v); };
  var pct = function (v) { return v == null ? "" : (v > 0 ? "+" : "") + v.toFixed(1) + "%"; };
  var pill = function (cls, t) { return '<span class="pill ' + cls + '">' + esc(t) + "</span>"; };
  var OWNER = { finance: "marco", sales: "dana" };
  var nice = function (c) { return String(c).replace(/_pct$/, " %").replace(/_/g, " "); };

  function hlAdded(sql, added) {
    var h = esc(sql);
    (added || []).forEach(function (a) {
      var rx = new RegExp("((?:\\w+\\.)?" + a[0] + "\\s*=\\s*'" + a[1] + "')", "g");
      h = h.replace(rx, '<mark class="add">$1</mark>');
    });
    return h;
  }

  /* ---------------------------------------------------------- pinboard */
  function lastMove(p) {
    for (var i = p.history.length - 1; i >= 0; i--) if (p.history[i].outcome === "changed" || p.history[i].outcome === "moved") return p.history[i];
    return null;
  }
  function state(p) {
    if (p.status === "paused") return ["no", "paused"];
    var m = lastMove(p);
    if (!m) return ["ok", "steady"];
    return m.outcome === "changed" ? ["amb", "moved past " + THRESH + "%"] : ["ok", "moved under " + THRESH + "%"];
  }
  var THRESH = 2;
  function bars(changes) {
    var mx = 0; changes.forEach(function (c) { if (c.change_pct != null) mx = Math.max(mx, Math.abs(c.change_pct)); });
    return changes.map(function (c) {
      if (c.change_pct == null) return '<div class="dl2"><span>' + esc(c.row) + "</span><em>" + (c.before == null ? "appeared" : "gone") + "</em></div>";
      var w = mx ? Math.max(4, 100 * Math.abs(c.change_pct) / mx) : 0, big = Math.abs(c.change_pct) >= THRESH;
      return '<div class="dl2' + (big ? " big" : "") + '"><span>' + esc(c.row === "(total)" ? nice(c.column) : c.row + " · " + nice(c.column)) + '</span><i style="width:' + w + '%"></i><em>' +
        num(c.before) + " → " + num(c.after) + " <b>" + pct(c.change_pct) + "</b></em></div>";
    }).join("");
  }
  function pinCard(p, D, mine) {
    var st = state(p), m = lastMove(p), U = D.svc.users[p.owner];
    var h = '<article class="pin ' + st[0] + '" id="pin-' + esc(p.id) + '"><header><div><div class="pt">' + esc(p.title) + '</div><div class="mini">' + esc(U.name) + " · pinned " + esc(p.pinned) + " · runs as " + esc(U.data) + "</div></div>" + pill(st[0], st[1]) + "</header>";
    if (p.status === "paused") {
      h += '<div class="paused"><b>Paused after ' + esc(p.history[p.history.length - 1].load) + ".</b> The query " + esc(p.paused_why) + ". Nothing from it was sent; " + esc(U.name.split(" ")[0]) + " was told on Slack.</div>";
    } else {
      var one = p.rows.length === 1 && p.rows[0].length === 1;
      h += one ? '<div class="pbig">' + num(p.rows[0][0]) + '<span class="mini"> ' + esc(nice(p.columns[0])) + "</span></div>"
        : '<table class="res"><thead><tr>' + p.columns.map(function (c) { return "<th>" + esc(nice(c)) + "</th>"; }).join("") + "</tr></thead><tbody>" + p.rows.slice(0, 5).map(function (r) {
          return "<tr>" + r.map(function (v) { return '<td class="' + (typeof v === "number" ? "n" : "") + '">' + num(v) + "</td>"; }).join("") + "</tr>"; }).join("") + "</tbody></table>";
      if (m) h += '<div class="gl" style="margin:12px 0 6px">What load ' + esc(m.load) + " changed</div>" + bars(m.changes) +
        (m.outcome === "changed" ? '<div class="mini" style="margin-top:6px">' + esc(U.name.split(" ")[0]) + " got one Slack message and the team’s webhook fired once.</div>"
          : '<div class="mini" style="margin-top:6px">Under the ' + THRESH + "% threshold: recorded, nobody alerted.</div>");
    }
    h += '<div class="loads">' + p.history.map(function (x) {
      var cls = x.outcome === "changed" ? "amb" : x.outcome === "paused" ? "no" : "ok";
      return '<span class="ld ' + cls + '" title="' + esc(x.at) + '">' + esc(x.load) + " · " + esc(x.outcome) + "</span>";
    }).join("") + '<span class="lsp"></span>' + (mine ? '<a class="ib" href="#" data-pincsv="' + esc(p.id) + '">CSV</a>' : "") + '<button class="ib" data-pinsql="' + esc(p.id) + '">SQL</button></div>';
    h += '<pre class="sql pinsql" hidden>' + esc(p.sql) + "</pre></article>";
    return h;
  }
  function timeline(D) {
    var V = D.svc, h = '<div class="tl">';
    h += '<div class="tlrow"><span class="tlt">Mon 06:00</span><span class="dotl ok"></span><span>Schema sync, questions, signals. Ravi corrects two revenue answers; code proposes a revenue definition and he applies it.</span></div>';
    V.webhook_log.forEach(function (w) {
      var ld = V.loads.filter(function (l) { return l.load === w.event_id; })[0];
      var txt = w.outcome === "accepted" ? "<b>Load " + esc(w.event_id) + "</b> signed and accepted. " + esc(ld ? ld.what : "")
        : w.outcome === "duplicate" ? "The sender retried " + esc(w.event_id) + ": recognised by its load id and ignored."
        : "A delivery with a bad signature was refused" + (w.reason ? " (" + esc(w.reason) + ")" : "") + "; nothing ran.";
      h += '<div class="tlrow"><span class="tlt">' + esc(w.at) + '</span><span class="dotl ' + (w.outcome === "accepted" ? "amb" : w.outcome === "duplicate" ? "ok" : "no") + '"></span><span>' + txt + "</span></div>";
    });
    return h + "</div>";
  }
  function pinboard(D, role, extra) {
    var V = D.svc, me = OWNER[role], U = V.users[me];
    var mine = V.pins.filter(function (p) { return p.owner === me; }), team = V.pins.filter(function (p) { return p.owner !== me; });
    var moved = V.pins.filter(function (p) { return state(p)[1].indexOf("past") > 0; }).length;
    var h = '<div class="nb wide"><div class="phead"><div><h1 class="h1">' + esc(U.name.split(" ")[0]) + "’s pinboard.</h1>" +
      '<p class="sub">Pinned answers re-run as their owner after every warehouse load. A number that moves ' + THRESH + "% or more is explained row by row and its owner hears about it once; a pin its owner may no longer read is paused, never shown.</p></div>" +
      '<div class="pstat"><div><b>' + V.pins.length + "</b><span>pins</span></div><div><b>" + V.loads.length + "</b><span>loads today</span></div><div><b>" + moved + '</b><span>moved past ' + THRESH + "%</span></div></div></div>";
    h += '<div class="pgrid"><div><div class="gl" style="margin:18px 0 10px">Yours</div><div class="pins">' +
      (extra.length ? extra.map(function (e) { return '<article class="pin ok"><header><div><div class="pt">' + esc(e.title) + '</div><div class="mini">' + esc(U.name) + ' · pinned just now · runs as ' + esc(U.data) + "</div></div>" + pill("ok", "waiting for the next load") + '</header><div class="mini">Pinned from the notebook in this session. In the service this re-runs on the next load.</div></article>'; }).join("") : "") +
      (mine.length ? mine.map(function (p) { return pinCard(p, D, true); }).join("") : '<div class="empty">Nothing pinned yet. Ask a question in the notebook and press <b>Pin</b> on the answer.</div>') + "</div>" +
      '<div class="gl" style="margin:22px 0 10px">The team’s</div><div class="pins">' + team.map(function (p) { return pinCard(p, D, false); }).join("") + "</div></div>" +
      '<aside class="pside"><div class="card"><div class="gl">Today’s loads</div>' + timeline(D) + '<p class="mini" style="margin:12px 0 0">dbt, Fivetran or the ERP call <code>POST /api/hooks/warehouse</code>, signed with HMAC-SHA256 over the timestamp and body. Each load id is handled once.</p></div></aside></div></div>';
    return h;
  }

  /* ---------------------------------------------------------- review */
  function review(D) {
    var V = D.svc, U = V.users, d = V.definitions[0];
    var h = '<div class="nb wide"><h1 class="h1">Review.</h1><p class="sub">Analysts verify answers or correct their SQL. A correction runs through the same guard, and from then on the corrected query answers that question for everyone. When corrections keep adding the same condition to the same metric, code proposes it as a definition.</p>';
    h += '<div class="rgrid"><div><div class="gl" style="margin:18px 0 10px">Corrections and verifications</div>' + V.corrections.map(function (c) {
      var asker = V.answers.filter(function (a) { return a.question === c.question; })[0];
      return '<article class="corr ' + c.verdict + '"><header><div><div class="pt">' + esc(c.question) + '</div><div class="mini">Asked by ' + esc(asker ? U[asker.user].name : "—") + " · " + (c.verdict === "corrected" ? "corrected" : "verified") + " by " + esc(U[c.by].name) + " · " + esc(c.at) + "</div></div>" +
        pill(c.verdict === "corrected" ? "amb" : "ok", c.verdict) + "</header>" +
        (c.verdict === "corrected" ? '<div class="sqlpair"><div><div class="gl">Claude wrote</div><pre class="sql sm">' + esc(c.old_sql) + '</pre></div><div><div class="gl">' + esc(U[c.by].name.split(" ")[0]) + ' changed it to</div><pre class="sql sm">' + hlAdded(c.sql, c.added) + "</pre></div></div>" +
          '<div class="delta"><span>' + num(c.before) + '</span><span class="arr">→</span><b>' + num(c.after) + "</b> " + pill("amb", pct(c.change_pct)) + (c.note ? '<span class="mini">“' + esc(c.note) + "”</span>" : "") + "</div>" +
          '<div class="mini">Condition added: ' + c.added.map(function (a) { return "<code>" + esc(a[0]) + " = '" + esc(a[1]) + "'</code>"; }).join(", ") + "</div>"
          : '<div class="mini">The query stands as written; it now answers this question for everyone, marked as verified.</div>') + "</article>";
    }).join("") + "</div>";
    h += '<aside class="rside"><div class="card defn"><div class="gl">Definition proposed by code</div>';
    if (d) {
      h += '<div class="dtext">' + esc(d.text) + "</div>" +
        '<div class="mini">Why: corrections to ' + d.questions.length + " different questions added <code>" + esc(d.column) + " = '" + esc(d.value) + "'</code> to a " + esc(d.metric) + " query: " + d.questions.map(function (q) { return "“" + esc(q) + "”"; }).join(" and ") + ". One correction is a fix; two are a rule nobody wrote down.</div>" +
        '<div class="gl" style="margin:16px 0 6px">What-if: answers it would change</div><table class="t"><thead><tr><th>Question</th><th class="n">Before</th><th class="n">With it</th></tr></thead><tbody>' +
        d.what_if.map(function (w) { return "<tr><td>" + esc(w.question) + '</td><td class="n">' + num(w.before) + '</td><td class="n"><b>' + num(w.after) + "</b> " + pct(w.change_pct) + "</td></tr>"; }).join("") + "</tbody></table>" +
        '<div class="applied">' + pill("ok", d.status) + " by " + esc(U[d.applied_by].name) + " (analyst lead) · " + esc(d.at) + '<div class="mini">Marco was refused when he tried: only analysts apply definitions.</div></div>';
      var after = V.answers.filter(function (a) { return a.definition; })[0];
      if (after) h += '<div class="gl" style="margin:16px 0 6px">The next time someone asked</div><div class="mini"><b>' + esc(U[after.user].name) + "</b> asked “" + esc(after.question) + "”. Claude’s SQL counted cancelled orders again; code added the condition before the query ran, and the answer says so.</div>";
    }
    h += "</div></aside></div></div>";
    return h;
  }

  /* ---------------------------------------------------------- tour */
  var KEY = "quarry.tour.v2";
  var STEPS = [
    { hash: "#/ask", sel: ".signals", t: "Signals nobody asked for", b: "Code watched every product, region and channel overnight. South’s tools discounts and its margin drop are linked as one story." },
    { hash: "#/ask", sel: "#roles", t: "Same question, two roles", b: "Switch to Dana (or press R). The margin question is refused for her: it reads unit cost. The database enforces that, not the prompt." },
    { hash: "#/pins", sel: ".pins", t: "Pins re-run after every load", b: "The ERP’s late cancellations moved Marco’s revenue pins by 4% and 8%. He was told once. Dana’s coupon pin was paused when coupon codes became finance-only." },
    { hash: "#/review", sel: ".defn", t: "Corrections teach", b: "Ravi fixed two revenue queries the same way. Code proposed “revenue counts completed orders only”, showed what it would change, and he applied it." },
    { hash: "#/guard", sel: ".own", t: "Now try to break it", b: "Write any SQL here. It runs through the real guard, loaded into this page. Hide salaries in a CTE, rename the email column: it holds." },
  ];
  var cur = -1;
  function show(i) {
    cur = i;
    document.querySelectorAll(".lit").forEach(function (el) { el.classList.remove("lit"); });
    var old = document.getElementById("coach"); if (old) old.remove();
    if (i < 0 || i >= STEPS.length) { try { localStorage.setItem(KEY, "done"); } catch (e) { /* private mode */ } return; }
    var s = STEPS[i];
    if (location.hash.indexOf(s.hash) !== 0) location.hash = s.hash;
    setTimeout(function () {
      var el = document.querySelector(s.sel);
      if (el) { el.classList.add("lit"); el.scrollIntoView({ block: "center", behavior: "smooth" }); }
      var c = document.createElement("div"); c.id = "coach"; c.setAttribute("role", "dialog"); c.setAttribute("aria-label", s.t);
      c.innerHTML = '<div class="cstep">' + (i + 1) + " of " + STEPS.length + "</div><b>" + esc(s.t) + "</b><p>" + esc(s.b) + '</p><div class="cbtn"><button data-tour="skip">Skip tour</button><button data-tour="next" class="runbtn">' + (i === STEPS.length - 1 ? "Done" : "Next →") + "</button></div>";
      document.body.appendChild(c);
      c.querySelector('[data-tour="next"]').focus();
    }, 120);
  }
  document.addEventListener("click", function (e) {
    var t = e.target.closest("[data-tour],[data-pinsql],[data-pincsv]");
    if (!t) return;
    if (t.dataset.tour === "next") return show(cur + 1);
    if (t.dataset.tour === "skip") return show(-1);
    if (t.dataset.tour === "start") return show(0);
    if (t.dataset.pinsql) { var pre = t.closest(".pin").querySelector(".pinsql"); pre.hidden = !pre.hidden; return; }
    if (t.dataset.pincsv) {
      e.preventDefault();
      var p = window.QUARRY.svc.pins.filter(function (x) { return x.id === t.dataset.pincsv; })[0];
      var lines = [p.columns.join(",")].concat(p.rows.map(function (r) { return r.join(","); }));
      var a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" })); a.download = p.id.toLowerCase() + ".csv"; a.click();
    }
  });
  document.addEventListener("keydown", function (e) {
    if (cur < 0 || !document.getElementById("coach")) return;
    if (e.key === "Escape") show(-1);
    else if (e.key === "ArrowRight") show(cur + 1);
  });
  function maybeStart() {
    var seen = null; try { seen = localStorage.getItem(KEY); } catch (e) { /* private mode */ }
    if (!seen && (!location.hash || location.hash === "#/ask")) setTimeout(function () { show(0); }, 600);
  }

  return { pinboard: pinboard, review: review, tour: show, maybeStart: maybeStart };
})();
