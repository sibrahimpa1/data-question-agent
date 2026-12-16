/* Governance and Admin pages. Everything here comes from the Python service run in
   quarry/service.py (demo_run), saved into the page: questions, deliveries, schema decisions,
   jobs and the audit chain. */
window.QuarryOps = (function () {
  "use strict";
  var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
  var pill = function (cls, t) { return '<span class="pill ' + cls + '">' + esc(t) + "</span>"; };
  var KIND = { answer: ["ok", "answered"], refused: ["no", "refused"], clarify: ["amb", "asked back"], offline: ["amb", "offline"] };
  var CLS = { quarantined: ["no", "quarantined"], allowed: ["ok", "allowed"], finance: ["amb", "finance only"], pii: ["no", "personal data"] };

  function governance(D) {
    var V = D.svc, U = V.users;
    var who = function (u) { return U[u] ? '<span class="nm">' + esc(U[u].name) + '</span><div class="mini">' + esc(U[u].role) + "</div>" : esc(u); };
    var refused = V.answers.filter(function (a) { return a.kind === "refused"; }).length, held = V.answers.filter(function (a) { return a.held; }).length;
    var h = '<div class="nb wide"><h1 class="h1">Governance.</h1><p class="sub">Who asked what, what each person was sent, and what happened to columns nobody has classified yet. Produced by the service run, Monday 2 November, and every line is also in the audit chain.</p>';
    h += '<div class="kpis ops">' + [[V.answers.length, "questions answered once each"], [refused, "refused by the guard"], [held, "draft held back"], [V.columns.length, "new columns quarantined on sync"], [V.audit.filter(function (e) { return e.action === "alert.withheld"; }).length, "cost signal withheld from sales"]].map(function (k) {
      return '<div class="kpi"><div class="bignum">' + k[0] + '</div><div class="klab">' + esc(k[1]) + "</div></div>";
    }).join("") + "</div>";
    h += '<div class="card" style="margin-top:16px"><div class="gl">Question log</div><table class="t qlog"><thead><tr><th>Asked</th><th>Who</th><th>Question</th><th>Outcome</th></tr></thead><tbody>' + V.answers.map(function (a) {
      var k = KIND[a.kind] || ["amb", a.kind];
      var note = a.why ? "Refused: the query " + a.why + "." : a.held ? "Claude's draft " + a.held + "; a plain answer from the rows was shown." : a.kind === "answer" ? "Read " + a.touched.length + " columns, " + a.rows + " rows." : "";
      if (a.verified_by) note += " Answered with the query " + U[a.verified_by].name + " verified.";
      if (a.definition) note += " The revenue definition was applied before the query ran.";
      return "<tr><td class=\"m\">" + esc(a.at) + "</td><td>" + who(a.user) + "</td><td>" + esc(a.question) + (note ? '<div class="mini">' + esc(note) + "</div>" : "") + "</td><td>" + pill(a.held ? "amb" : k[0], a.held ? "held back" : k[1]) + "</td></tr>";
    }).join("") + '</tbody></table><p class="mini" style="margin:10px 0 0">Dana asked the margin question twice; it was answered once. The first question waited out a Claude 529 and was retried. Lena is an admin and can’t query data at all.</p></div>';
    h += '<div class="grid2" style="margin-top:16px"><div class="card"><div class="gl">New columns in the warehouse</div><p class="mini" style="margin:0 0 10px">The nightly sync lists the warehouse’s columns. Anything the policy has never seen is denied to every role and left out of the schema Claude sees, until an admin classifies it.</p><table class="t"><tbody>' + V.columns.map(function (c) {
      var k = CLS[c.status];
      return '<tr><td class="m">' + esc(c.table + "." + c.column) + '<div class="mini">' + esc(c.type) + ", quarantined on sync</div></td><td style=\"text-align:right\">" + pill(k[0], k[1]) + "</td></tr>";
    }).join("") + '</tbody></table><div class="classes">' + Object.keys(V.classes).map(function (k) { return "<div>" + pill(CLS[k][0], CLS[k][1]) + " " + esc(V.classes[k]) + "</div>"; }).join("") + "</div></div>";
    var rep = V.deliveries.filter(function (d) { return d.what === "Monday report"; }), sig = V.deliveries.filter(function (d) { return d.what !== "Monday report"; });
    h += '<div class="card"><div class="gl">What each person was sent</div><table class="t"><tbody>' + rep.map(function (d) {
      return "<tr><td>" + who(d.user) + '</td><td>Monday report by ' + esc(d.channel) + '<div class="mini">' + esc(d.kpis.join(", ")) + (d.cut ? " · " + esc(d.cut) : " · full report") + "</div></td><td style=\"text-align:right\">" + pill(d.cut ? "amb" : "ok", d.cut ? "sales cut" : "full") + "</td></tr>";
    }).join("") + Object.keys(U).filter(function (u) { return sig.some(function (d) { return d.user === u; }); }).map(function (u) {
      var mine = sig.filter(function (d) { return d.user === u; }).map(function (d) { return d.what.replace("Signal ", ""); });
      var miss = V.signals.filter(function (s) { return mine.indexOf(s.id) < 0; });
      return "<tr><td>" + who(u) + "</td><td>Signals " + esc(mine.sort().join(", ")) + (miss.length ? '<div class="mini">' + esc(miss.map(function (s) { return s.id + " (" + s.metric.toLowerCase() + ")"; }).join(", ")) + " withheld: built on unit cost</div>" : "") + "</td><td style=\"text-align:right\">" + pill(miss.length ? "amb" : "ok", miss.length ? "filtered" : "all") + "</td></tr>";
    }).join("") + '</tbody></table><p class="mini" style="margin:10px 0 0">The sales cut drops margin and keeps only the narrative sentences that don’t mention it; every number left is still checked against the KPIs.</p></div></div></div>';
    return h;
  }

  function admin(D) {
    var V = D.svc, R = V.roles;
    var refusals = V.audit.filter(function (e) { return e.action === "refused"; }).length;
    var retried = V.notable.filter(function (j) { return j.attempts > 1; }).length;
    var h = '<div class="nb wide"><h1 class="h1">Admin.</h1><p class="sub">Every question, scan, alert, report delivery and schema sync is a background job with an idempotency key. Failures retry with backoff; a job that can never succeed waits in the error queue for an admin. Every action, and every refusal, is in a hash-chained audit log.</p>';
    h += '<div class="kpis ops">' + [[(V.counts.done || 0), "jobs done"], [retried, "recovered on retry"], [(V.counts.dropped || 0), "dropped from errors"], [refusals, "refused by role"], [V.verify.ok ? "intact" : "broken", "audit chain"]].map(function (k, i) {
      return '<div class="kpi"><div class="bignum' + (i === 4 ? (V.verify.ok ? " okc" : " badc") : "") + '">' + esc(k[0]) + '</div><div class="klab">' + esc(k[1]) + "</div></div>";
    }).join("") + "</div>";
    h += '<div class="grid2" style="margin-top:16px"><div class="card"><div class="gl">Jobs</div><table class="t"><thead><tr><th>Kind</th><th class="n">Done</th><th class="n">Retried</th><th class="n">Dropped</th></tr></thead><tbody>' + V.kinds.map(function (k) {
      return '<tr><td class="m">' + esc(k.kind) + '</td><td class="n">' + k.done + '</td><td class="n">' + (k.retried || "·") + '</td><td class="n">' + (k.dropped || "·") + "</td></tr>";
    }).join("") + '</tbody></table><div class="gl" style="margin:14px 0 6px">Retries and errors</div>' + V.notable.map(function (j) {
      return '<div class="jobrow"><span class="m">#' + j.id + " " + esc(j.kind) + "</span> " + pill(j.status === "done" ? "ok" : "no", j.status === "done" ? "done on attempt " + j.attempts : j.status) + '<div class="mini">' + esc(j.at) + " · " + esc(j.error) + (j.status === "dropped" ? " · dropped by Lena (admin) after Ravi was refused" : "") + "</div></div>";
    }).join("") + "</div>";
    h += '<div class="stack"><div class="card"><div class="gl">Who may do what</div><table class="t"><thead><tr><th>Permission</th>' + R.roles.map(function (r) { return '<th class="mc">' + esc(r) + "</th>"; }).join("") + "</tr></thead><tbody>" + Object.keys(R.actions).map(function (p) {
      return '<tr><td class="m">' + esc(p) + "</td>" + R.actions[p].map(function (x) { return '<td class="mc">' + (x ? '<span class="okc">●</span>' : '<span class="mute">·</span>') + "</td>"; }).join("") + "</tr>";
    }).join("") + '</tbody></table><p class="mini" style="margin:8px 0 0">What each person may <i>read</i> is decided separately, by the guard’s policy for their data role: finance or sales.</p></div>';
    h += '<div class="card"><div class="gl">Integrations</div><table class="t"><tbody>' + V.integrations.map(function (a) {
      return "<tr><td><b>" + esc(a.name) + '</b></td><td>' + pill("amb", a.mode) + '</td><td class="n">' + a.calls + '</td><td class="m mini">' + esc(a.env.join(" ")) + "</td></tr>";
    }).join("") + "</tbody></table></div></div></div>";
    h += '<div class="grid2" style="margin-top:16px"><div class="card"><div class="gl">API keys</div><table class="t"><tbody>' + V.keys.map(function (k) {
      return '<tr><td class="m">' + esc(k.prefix) + "…</td><td>" + esc(k.label) + '<div class="mini">acts as ' + esc(V.users[k.user_id].name) + ", created by " + esc(V.users[k.created_by].name) + "</div></td><td style=\"text-align:right\">" + pill(k.revoked ? "no" : "ok", k.revoked ? "revoked" : "active") + "</td></tr>";
    }).join("") + '</tbody></table><p class="mini" style="margin:10px 0 0">Shown once, stored as a SHA-256 hash. A key acts as its user, so the same role checks and guard policy apply to a script. Every caller has a token-bucket rate limit (' + esc(V.settings.rate_per_minute) + " a minute).</p>" +
      '<div class="gl" style="margin-top:14px">Settings, with allowed ranges</div><table class="t"><tbody>' + Object.keys(V.settings_ranges).map(function (k) {
        return '<tr><td class="m">' + esc(k) + '</td><td class="n">' + esc(V.settings[k]) + '</td><td class="mini">' + esc(V.settings_ranges[k].join(" to ")) + "</td></tr>";
      }).join("") + '</tbody></table><p class="mini" style="margin:8px 0 0">Database schema at migration ' + esc(V.schema_version) + ".</p></div>";
    h += '<div class="card"><div class="gl">Outgoing webhooks</div>' + V.webhooks.map(function (w) {
      return '<div class="jobrow"><span class="m">' + esc(w.url) + '</span><div class="mini">' + esc(w.events.join(", ")) + " · secret " + esc(w.secret) + "</div></div>";
    }).join("") + '<table class="t" style="margin-top:8px"><tbody>' + V.webhook_out.map(function (d) {
      return '<tr><td class="m">' + esc(d.at) + '</td><td class="m">' + esc(d.event) + '</td><td style="text-align:right">' + pill(d.ok ? "ok" : "no", d.ok ? "delivered" : "503, retried") + "</td></tr>";
    }).join("") + '</tbody></table><p class="mini" style="margin:10px 0 0">Signed with HMAC-SHA256 over the timestamp and body (<code>X-Quarry-Signature</code>), retried with backoff, once per event id.</p>' +
      '<div class="gl" style="margin-top:14px">Incoming: warehouse loads</div><table class="t"><tbody>' + V.webhook_log.map(function (w) {
        return '<tr><td class="m">' + esc(w.at) + '</td><td class="m">' + esc(w.event_id || "—") + '</td><td style="text-align:right">' + pill(w.outcome === "accepted" ? "ok" : w.outcome === "duplicate" ? "amb" : "no", w.outcome + (w.reason ? ": " + w.reason : "")) + "</td></tr>";
      }).join("") + "</tbody></table></div></div>";
    h += '<div class="card" style="margin-top:16px"><div class="gl">Audit log, newest first</div><div class="audit">' + V.audit.slice(0, 14).map(function (e) {
      var d = e.detail || {}, extra = d.why || d.question || d["class"] || d.error || (d.to != null ? JSON.stringify(d.to) : "") || "";
      return '<div class="arow"><span class="m">' + esc(e.at) + '</span><span class="act' + (e.action === "refused" ? " badc" : "") + '">' + esc(e.action) + "</span><span>" + esc(e.actor) + (e.target ? ' <span class="mute">' + esc(e.target) + "</span>" : "") + (extra ? '<div class="mini">' + esc(String(extra).slice(0, 120)) + "</div>" : "") + '</span><span class="m mute">' + esc(e.hash) + "</span></div>";
    }).join("") + "</div></div>";
    h += '<div class="card" style="margin-top:16px"><div class="gl">Structured logs</div><pre class="logs">' + V.logs.slice(-16).map(function (l) { return esc(JSON.stringify(l)); }).join("\n") + "</pre></div></div>";
    return h;
  }

  return { governance: governance, admin: admin };
})();
