// Runs quarry/web.py inside Pyodide (the engine the live demo uses) on the cases in
// <cases.json> and writes the results to <out.json>. tests/test_quarry.py compares
// them with CPython. Needs: npm install --no-save --prefix tests pyodide@0.27.7
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { loadPyodide } from "pyodide";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const [casesFile, outFile] = process.argv.slice(2);
const cases = JSON.parse(fs.readFileSync(casesFile, "utf8"));
const py = await loadPyodide();
await py.loadPackage("sqlite3", { messageCallback: () => {} });
py.FS.mkdirTree("/home/pyodide/quarry");
for (const f of ["__init__.py", "warehouse.py", "guard.py", "agent.py", "questions.py", "recorded.json", "web.py", "semantic.py", "reader.py", "explain.py", "live.py", "pins.py"]) {
  py.FS.writeFile(`/home/pyodide/quarry/${f}`, fs.readFileSync(path.join(root, "quarry", f), "utf8"));
}
py.runPython("import sys\nsys.path.insert(0, '/home/pyodide')\nfrom quarry import web\nweb.ensure()");
const out = cases.map(([sql, role]) => {
  if (sql.op) {
    py.globals.set("_op", sql.op);
    py.globals.set("_args", JSON.stringify(sql.args));
    return JSON.parse(py.runPython("web.call_json(_op, _args)"));
  }
  py.globals.set("_sql", sql);
  py.globals.set("_role", role);
  return JSON.parse(py.runPython("web.run(_sql, _role)"));
});
fs.writeFileSync(outFile, JSON.stringify(out));
