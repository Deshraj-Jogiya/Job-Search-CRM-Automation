// Runs practice code in the visitor's own browser (Pyodide, Python compiled to WebAssembly) inside a Web Worker, so a
// slow or endless loop can be stopped by ending the worker. Code typed on the coding page never reaches the server.
/* global importScripts, loadPyodide */
"use strict";
importScripts("https://cdn.jsdelivr.net/pyodide/v0.27.7/full/pyodide.js");

var RUNNER = [
    "import json",
    "def _cp_run(job):",
    "    results = []",
    "    for check in job['checks']:",
    "        ns = {}",
    "        try:",
    "            exec('import io\\n' + job.get('setup', ''), ns)",
    "            exec(job['code'], ns)",
    "            got = json.loads(json.dumps(eval(check['call'], ns), default=str))",
    "            results.append({'call': check['call'], 'ok': got == check['expect'],",
    "                            'got': json.dumps(got), 'expect': json.dumps(check['expect'])})",
    "        except Exception as e:",
    "            results.append({'call': check['call'], 'ok': False, 'error': type(e).__name__ + ': ' + str(e),",
    "                            'expect': json.dumps(check['expect'])})",
    "    return json.dumps(results)",
    // SQL: the visitor's query and the reference query both run on the shown rows and on a second set with more rows.
    "def _cp_sql(job):",
    "    import sqlite3",
    "    results = []",
    "    for name, setup in (('The rows shown', job['setup']), ('A second set with more rows', job['setup'] + job['extra'])):",
    "        db = sqlite3.connect(':memory:')",
    "        for statement in setup:",
    "            db.execute(statement)",
    "        want = [list(r) for r in db.execute(job['reference'])]",
    "        try:",
    "            got = [list(r) for r in db.execute(job['code'])]",
    "            if 'ORDER BY' in job['reference'].upper().rsplit(')', 1)[-1]:",
    "                ok = got == want",
    "            else:",
    "                ok = sorted(got, key=str) == sorted(want, key=str)",
    "            results.append({'call': name, 'ok': ok, 'got': json.dumps(got), 'expect': json.dumps(want)})",
    "        except Exception as e:",
    "            results.append({'call': name, 'ok': False, 'error': type(e).__name__ + ': ' + str(e), 'expect': json.dumps(want)})",
    "    return json.dumps(results)",
].join("\n");

var ready = loadPyodide().then(function (py) {
    return py.loadPackage("sqlite3").then(function () { py.runPython(RUNNER); return py; });
});

self.onmessage = function (event) {
    var job = event.data;
    ready.then(function (py) {
        if (job.warmup) { self.postMessage({ ready: true }); return; }
        py.globals.set("_cp_job", py.toPy(job));
        self.postMessage({ results: JSON.parse(py.runPython(job.reference ? "_cp_sql(_cp_job)" : "_cp_run(_cp_job)")) });
    }).catch(function (err) {
        self.postMessage({ failed: String(err && err.message || err) });
    });
};
