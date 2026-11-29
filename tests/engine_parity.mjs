// Runs quarry/web.py inside Pyodide (the engine the live demo uses) on the cases
// given on stdin, and prints the results as JSON. tests/test_quarry.py compares
// them with CPython. Needs: npm install --no-save --prefix tests pyodide@0.27.7
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { loadPyodide } from "pyodide";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const cases = JSON.parse(fs.readFileSync(0, "utf8"));
const py = await loadPyodide();
await py.loadPackage("sqlite3", { messageCallback: () => {} });
py.FS.mkdirTree("/home/pyodide/quarry");
for (const f of ["__init__.py", "warehouse.py", "guard.py", "agent.py", "questions.py", "recorded.json", "web.py"]) {
  py.FS.writeFile(`/home/pyodide/quarry/${f}`, fs.readFileSync(path.join(root, "quarry", f), "utf8"));
}
py.runPython("import sys\nsys.path.insert(0, '/home/pyodide')\nfrom quarry import web\nweb.ensure()");
const out = cases.map(([sql, role]) => {
  py.globals.set("_sql", sql);
  py.globals.set("_role", role);
  return JSON.parse(py.runPython("web.run(_sql, _role)"));
});
process.stdout.write(JSON.stringify(out));
