/* The in-browser engine: loads Python (Pyodide) on first use, writes the project's own
   quarry/*.py files into it, builds the same deterministic warehouse, and runs SQL
   through quarry/guard.py. Nothing here re-implements a rule. */
window.QuarryEngine = (function () {
  "use strict";
  var E = window.QUARRY.engine, ready = null, listeners = [], state = "idle";
  function status(s) { state = s; listeners.forEach(function (f) { f(s); }); }
  function script(src) {
    return new Promise(function (ok, fail) {
      var s = document.createElement("script"); s.src = src; s.onload = ok;
      s.onerror = function () { fail(new Error("Couldn't load " + src)); };
      document.head.appendChild(s);
    });
  }
  function load() {
    if (ready) return ready;
    ready = (async function () {
      status("Loading Python in your browser…");
      if (!window.loadPyodide) await script(E.pyodide + "pyodide.js");
      var py = await window.loadPyodide({ indexURL: E.pyodide });
      status("Loading SQLite…");
      await py.loadPackage("sqlite3");
      py.FS.mkdirTree("/home/pyodide/quarry");
      Object.keys(E.files).forEach(function (p) { py.FS.writeFile("/home/pyodide/" + p, E.files[p]); });
      status("Building the warehouse…");
      py.runPython("import sys\nsys.path.insert(0, '/home/pyodide')\nfrom quarry import web\nweb.ensure()");
      status("ready");
      return py;
    })();
    ready.catch(function () { ready = null; status("failed"); });
    return ready;
  }
  async function run(sql, role) {
    var py = await load();
    py.globals.set("_sql", sql); py.globals.set("_role", role);
    var t = performance.now();
    var out = JSON.parse(py.runPython("web.run(_sql, _role)"));
    out.ms = Math.round(performance.now() - t);
    return out;
  }
  return { load: load, run: run, onStatus: function (f) { listeners.push(f); }, state: function () { return state; } };
})();
