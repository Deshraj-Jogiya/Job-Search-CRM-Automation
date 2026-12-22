// Coding tab: fill-the-missing-step and write-it-yourself editors checked in the browser (prep_runner_worker.js),
// hints shown one at a time, the explain-it-aloud reveal, and the stuck timer. Nothing typed here is sent anywhere.
(function () {
    "use strict";
    var RUN_LIMIT_MS = 6000;
    var worker = null;
    var warm = null;

    function newWorker() {
        worker = new Worker("/static/js/prep_runner_worker.js");
        warm = new Promise(function (resolve, reject) {
            worker.onmessage = function (e) { if (e.data.ready) resolve(); else if (e.data.failed) reject(new Error(e.data.failed)); };
            worker.onerror = function () { reject(new Error("Python could not load. Check the connection and try again.")); };
            worker.postMessage({ warmup: true });
        });
        return warm;
    }

    function run(job) {
        var loading = worker ? warm : newWorker();
        return loading.then(function () {
            return new Promise(function (resolve, reject) {
                var timer = setTimeout(function () {
                    worker.terminate(); worker = null;
                    reject(new Error("Stopped after " + RUN_LIMIT_MS / 1000 + " seconds: the code may loop forever. Check the loop's exit condition."));
                }, RUN_LIMIT_MS);
                worker.onmessage = function (e) {
                    clearTimeout(timer);
                    if (e.data.failed) reject(new Error(e.data.failed)); else resolve(e.data.results);
                };
                worker.postMessage(job);
            });
        });
    }

    function show(out, results) {
        out.innerHTML = "";
        var passed = results.filter(function (r) { return r.ok; }).length;
        var head = document.createElement("p");
        head.className = passed === results.length ? "prep-run-ok" : "prep-run-bad";
        head.textContent = passed === results.length
            ? "All " + results.length + " checks pass. Rate it, then redo it cold on a later day."
            : passed + " of " + results.length + " checks pass.";
        out.appendChild(head);
        var ul = document.createElement("ul");
        ul.className = "prep-list prep-run-list";
        results.forEach(function (r) {
            var li = document.createElement("li");
            var code = document.createElement("code");
            code.textContent = r.call;
            li.appendChild(document.createTextNode(r.ok ? "Pass: " : "Fail: "));
            li.appendChild(code);
            li.appendChild(document.createTextNode(r.error ? " raised " + r.error : (r.ok ? "" : " gave " + r.got) + (r.ok ? "" : ", expected " + r.expect)));
            ul.appendChild(li);
        });
        out.appendChild(ul);
    }

    function check(button, out, job) {
        button.disabled = true;
        out.textContent = worker ? "Running..." : "Loading Python in your browser (first run takes a few seconds)...";
        run(job).then(function (results) { show(out, results); })
            .catch(function (err) { out.textContent = err.message; })
            .then(function () { button.disabled = false; });
    }

    // Tab inserts four spaces in code boxes instead of leaving the box (Esc then Tab leaves it).
    document.addEventListener("keydown", function (e) {
        var t = e.target;
        if (e.key !== "Tab" || !t.classList || !t.classList.contains("prep-editor") || t.dataset.escaped) return;
        e.preventDefault();
        var s = t.selectionStart;
        t.value = t.value.slice(0, s) + "    " + t.value.slice(t.selectionEnd);
        t.selectionStart = t.selectionEnd = s + 4;
    });
    document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && e.target.classList && e.target.classList.contains("prep-editor")) {
            e.target.dataset.escaped = "1";
            setTimeout(function () { delete e.target.dataset.escaped; }, 1500);
        }
    });

    function autosize(area) {
        area.rows = Math.max(4, area.value.split("\n").length + 1);
    }

    // ---- fill the missing step: one step's lines are hidden; write only those
    document.querySelectorAll(".prep-gap").forEach(function (box) {
        var lines = JSON.parse(box.getAttribute("data-lines"));
        var steps = JSON.parse(box.getAttribute("data-steps"));
        var job = JSON.parse(box.getAttribute("data-job"));
        var before = box.querySelector("[data-gap-before]");
        var after = box.querySelector("[data-gap-after]");
        var area = box.querySelector("textarea");
        var label = box.querySelector("[data-gap-label]");
        var out = box.querySelector("[data-gap-out]");
        var answer = box.querySelector("[data-gap-answer]");
        var current = 0;
        var order = [];
        for (var i = 1; i <= steps.length; i++) order.push(i);

        function pick(step) {
            current = step;
            // the longest unbroken run of this step's lines, so no other step's lines are hidden with it
            var first = -1, last = -2, start = -1;
            lines.concat([{ step: -1 }]).forEach(function (l, i) {
                if (l.step === step) { if (start < 0) start = i; return; }
                if (start >= 0 && i - 1 - start > last - first) { first = start; last = i - 1; }
                start = -1;
            });
            var hidden = lines.slice(first, last + 1);
            var indent = (hidden[0].code.match(/^\s*/) || [""])[0];
            before.textContent = lines.slice(0, first).map(function (l) { return l.code; }).join("\n");
            after.textContent = lines.slice(last + 1).map(function (l) { return l.code; }).join("\n");
            area.value = indent + "# Step " + step + ": " + steps[step - 1] + "\n" + indent;
            autosize(area);
            answer.textContent = hidden.map(function (l) { return l.code; }).join("\n");
            answer.parentElement.open = false;
            label.textContent = "Missing: step " + step + " of " + steps.length + ". Write only these lines, at the indent shown.";
            out.textContent = "";
        }
        box.querySelector("[data-gap-next]").addEventListener("click", function () {
            var idx = order.indexOf(current);
            pick(order[(idx + 1) % order.length]);
        });
        area.addEventListener("input", function () { autosize(area); });
        box.querySelector("[data-gap-check]").addEventListener("click", function (e) {
            var code = [before.textContent, area.value.replace(/\s+$/, ""), after.textContent].filter(Boolean).join("\n");
            check(e.target, out, { code: code, setup: job.setup, checks: job.checks });
        });
        pick(1);
    });

    // ---- write it yourself: with notes (the steps as comments) or with nothing open
    document.querySelectorAll(".prep-write").forEach(function (box) {
        var job = JSON.parse(box.getAttribute("data-job"));
        var area = box.querySelector("textarea");
        var out = box.querySelector("[data-write-out]");
        var card = box.closest(".prep-card");
        var key = "cp-write-" + box.getAttribute("data-id");

        function starter(mode) {
            if (job.reference) return mode === "cold" ? "" : job.comments.join("\n") + "\n";
            return mode === "cold" ? job.signature + "\n    " : job.signature + "\n" + job.comments.join("\n") + "\n";
        }
        function setMode(mode) {
            box.setAttribute("data-mode", mode);
            if (card) card.classList.toggle("prep-notes-hidden", !!card.querySelector(".prep-mode input[value=cold]:checked"));
            if (!area.value.trim() || area.value === starter(mode === "cold" ? "notes" : "cold")) area.value = starter(mode);
            autosize(area);
        }
        try { area.value = window.localStorage.getItem(key) || ""; } catch (e) { /* storage blocked */ }
        box.querySelectorAll("input[type=radio]").forEach(function (r) {
            r.addEventListener("change", function () { if (r.checked) setMode(r.value); });
        });
        setMode("notes");
        area.addEventListener("input", function () {
            autosize(area);
            try { window.localStorage.setItem(key, area.value); } catch (e) { /* storage blocked */ }
        });
        box.querySelector("[data-write-reset]").addEventListener("click", function () {
            area.value = starter(box.getAttribute("data-mode"));
            autosize(area);
            out.textContent = "";
            try { window.localStorage.removeItem(key); } catch (e) { /* storage blocked */ }
        });
        box.querySelector("[data-write-check]").addEventListener("click", function (e) {
            check(e.target, out, { code: area.value, setup: job.setup, checks: job.checks, reference: job.reference, extra: job.extra });
        });
    });

    // ---- hints: one at a time
    document.querySelectorAll(".prep-hints").forEach(function (box) {
        var hints = box.querySelectorAll("[data-hint]");
        var btn = box.querySelector("[data-hint-next]");
        var shown = 0;
        btn.addEventListener("click", function () {
            if (shown < hints.length) { hints[shown].hidden = false; shown += 1; }
            btn.textContent = shown < hints.length ? "Show hint " + (shown + 1) : "No more hints: study the solution, then redo it in 1 day";
            if (shown >= hints.length) btn.disabled = true;
        });
    });

    // ---- explain it out loud, then check the step labels
    document.querySelectorAll("[data-explain-reveal]").forEach(function (btn) {
        btn.addEventListener("click", function () {
            var box = btn.closest(".prep-explain");
            box.classList.add("prep-explained");
            btn.hidden = true;
        });
    });

    // ---- timers: a stuck timer for coding, answer-length timers for spoken answers
    document.querySelectorAll(".prep-timer").forEach(function (box) {
        var face = box.querySelector("[data-timer-face]");
        var note = box.querySelector("[data-timer-note]");
        var marks = JSON.parse(box.getAttribute("data-marks") || "[]");
        var limit = 0, started = 0, tick = null;
        function fmt(s) { var m = Math.floor(s / 60); s = s % 60; return m + ":" + (s < 10 ? "0" : "") + s; }
        function stop() { clearInterval(tick); tick = null; }
        function step() {
            var gone = Math.floor((Date.now() - started) / 1000);
            face.textContent = fmt(Math.max(0, limit - gone));
            marks.forEach(function (m) { if (gone >= m.at && limit >= m.at) note.textContent = m.say; });
            if (gone >= limit) { stop(); box.classList.add("prep-timer-done"); }
        }
        box.querySelectorAll("[data-timer-start]").forEach(function (b) {
            b.addEventListener("click", function () {
                stop();
                limit = parseInt(b.getAttribute("data-timer-start"), 10);
                started = Date.now();
                note.textContent = "";
                box.classList.remove("prep-timer-done");
                step();
                tick = setInterval(step, 500);
            });
        });
        box.querySelector("[data-timer-stop]").addEventListener("click", function () { stop(); face.textContent = "0:00"; note.textContent = ""; });
    });
})();
