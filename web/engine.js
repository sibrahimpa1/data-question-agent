/* The in-browser engine. A worker loads Python (Pyodide) on first use, writes the project's own quarry/*.py files into it,
   builds the same warehouse and answers through quarry/web.py. Nothing here re-implements a rule. The first screens come
   from answers saved at build time under the same keys. */
window.Engine = (function () {
  "use strict";
  const E = window.QUARRY.engine, cache = window.QUARRY.book.cache, waiting = new Map(), listeners = [];
  let worker = null, seq = 0, state = "idle";

  function work(E) {
    let py = null;
    const say = (s) => postMessage({ state: s });
    const ready = (async () => {
      say("Loading Python");
      importScripts(E.pyodide + "pyodide.js");
      py = await loadPyodide({ indexURL: E.pyodide });
      await py.loadPackage("sqlite3", { messageCallback() {} });
      py.FS.mkdirTree("/home/pyodide/quarry");
      for (const p of Object.keys(E.files)) py.FS.writeFile("/home/pyodide/" + p, E.files[p]);
      say("Building the warehouse");
      py.runPython("import sys\nsys.path.insert(0, '/home/pyodide')\nfrom quarry import web\nweb.ensure()");
      say("ready");
    })();
    ready.catch((e) => postMessage({ state: "failed", why: String(e.message || e) }));
    onmessage = async (m) => {
      try {
        await ready;
        py.globals.set("_op", m.data.op);
        py.globals.set("_args", JSON.stringify(m.data.args));
        postMessage({ id: m.data.id, out: JSON.parse(py.runPython("web.call_json(_op, _args)")) });
      } catch (e) {
        postMessage({ id: m.data.id, error: String(e.message || e) });
      }
    };
  }

  function set(s) { state = s; listeners.forEach((f) => f(s)); }
  function start() {
    if (worker) return;
    const src = URL.createObjectURL(new Blob(["(" + work + ")(" + JSON.stringify(E).replace(/</g, "\\u003c") + ")"], { type: "text/javascript" }));
    worker = new Worker(src);
    worker.onmessage = (m) => {
      if (m.data.state) {
        if (m.data.state === "failed") stop();
        return set(m.data.state);
      }
      const w = waiting.get(m.data.id);
      waiting.delete(m.data.id);
      if (w) m.data.error ? w.no(new Error(m.data.error)) : w.ok(m.data.out);
    };
    worker.onerror = () => { stop(); set("failed"); };
  }
  function stop() {
    if (worker) worker.terminate();
    worker = null;
    waiting.forEach((w) => w.no(new Error("offline")));
    waiting.clear();
  }
  /* JSON with sorted keys: the same text sitebuild.py makes of a request. */
  function text(v) {
    if (Array.isArray(v)) return "[" + v.map(text).join(",") + "]";
    if (v && typeof v === "object") return "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + text(v[k])).join(",") + "}";
    return JSON.stringify(v);
  }
  function call(op, args) {
    const k = text([op, args]);
    if (cache[k]) return Promise.resolve(cache[k]);
    start();
    return new Promise((ok, no) => {
      const id = ++seq;
      waiting.set(id, { ok, no });
      worker.postMessage({ id, op, args });
    }).then((out) => { if (op !== "sql") cache[k] = out; return out; });
  }
  return { call, start, text, saved: (op, args) => !!cache[text([op, args])], on: (f) => listeners.push(f), state: () => state };
})();
