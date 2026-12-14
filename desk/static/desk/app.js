(() => {
  const STEPS = {router: "Understand the request", planner: "Plan searches", search: "Search the web",
    crawl: "Read the pages", extract: "Pick out evidence", verify: "Check quotes", score: "Rate sources",
    judge: "Weigh the evidence", writer: "Write the answer", cite: "Check citations", chart: "Draw graphs"};
  const CHARTS = {sources: "Graph source credibility", data: "Graph the data", stance: "Graph the evidence"};
  const PLACEHOLDER = {research: "Ask a research question", factcheck: "Paste a claim to check"};
  const ACTION = {research: "Search", factcheck: "Check claim"};

  const $ = (s) => document.querySelector(s);
  const all = (s) => document.querySelectorAll(s);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
  const link = (url, text) => `<a href="${esc(safeUrl(url))}" target="_blank" rel="noopener noreferrer">${esc(text)}</a>`;
  const cap = (s) => String(s || "").charAt(0).toUpperCase() + String(s || "").slice(1);
  const withCites = (t) => esc(t).replace(/((?:\s*\[\d+\])+)([.!?])/g, "$2$1").replace(/\s*\[(\d+)\]/g, '<a href="#" class="cite" data-n="$1" aria-label="Show source $1">$1</a>');
  const list = (title, items, row) => (items && items.length
    ? `<details><summary>${title} (${items.length})</summary><ul class="plain">${items.map((x) => `<li>${row(x)}</li>`).join("")}</ul></details>` : "");

  const newId = () => Math.random().toString(36).slice(2) + Date.now().toString(36);
  let SID;
  try { SID = sessionStorage.getItem("sid") || newId(); sessionStorage.setItem("sid", SID); } catch (_) { SID = newId(); }

  let mode = "research", stream = null, current = null, run = 0, count = 0, chain = Promise.resolve();
  const charts = new Map();

  if (window.Chart) { Chart.defaults.color = "#1f1e1d"; Chart.defaults.borderColor = "#e9e4df"; }

  // ---------- progress ----------
  function resetSteps() {
    $("#steps").innerHTML = Object.entries(STEPS).map(([id, name]) => `<li id="step-${id}">${name}<small></small></li>`).join("");
    $("#log").innerHTML = "";
  }
  function setStep(e) {
    const el = $("#step-" + e.node);
    if (!el) return;
    el.className = e.state;
    if (e.msg) {
      el.querySelector("small").textContent = e.msg;
      const li = document.createElement("li");
      li.textContent = `${STEPS[e.node]}: ${e.msg}`;
      $("#log").appendChild(li);
    }
  }

  // ---------- charts ----------
  function drawChart(host, spec) {
    host.hidden = false;
    if (!window.Chart) { host.textContent = "The graph library did not load. Check your internet connection and reload."; return; }
    host.innerHTML = "<canvas></canvas>";
    const colors = ["#d97757", "#1f1e1d", "#f0b49c", "#8a857f", "#ad4f2d", "#d8d2cb"];
    const pie = spec.type === "doughnut";
    const datasets = spec.datasets.map((d, i) => ({
      label: d.label, data: d.data, hidden: d.hidden,
      backgroundColor: pie ? spec.labels.map((_, j) => colors[j % colors.length])
        : spec.signed ? d.data.map((v) => (v >= 0 ? colors[0] : colors[1])) : colors[i % colors.length],
      borderColor: pie ? "#fff" : colors[i % colors.length],
      borderWidth: spec.type === "line" ? 2 : 1, tension: 0, pointRadius: spec.type === "line" ? 4 : 0,
    }));
    new Chart(host.querySelector("canvas"), {
      type: spec.type, data: {labels: spec.labels, datasets},
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: {title: {display: !!spec.title, text: spec.title}, legend: {display: pie || datasets.filter((d) => !d.hidden).length > 1}},
        scales: pie ? {} : {y: {beginAtZero: true, title: {display: true, text: spec.y_label}}, x: {title: {display: true, text: spec.x_label}}},
      },
    });
  }

  // ---------- results ----------
  function sourcesHtml(e) {
    if (!e.sources || !e.sources.length) return "";
    const rows = e.sources.map((s) => `<li data-n="${s.n ?? ""}">
        <span class="num">${s.n ?? ""}</span>
        <div class="info">${link(s.url, String(s.title).slice(0, 100))}
          <div class="muted">${esc(s.domain)}</div>
          <div class="muted"><span class="meter"><i style="width:${Number(s.score) || 0}%"></i></span>${esc(s.score)} out of 100, ${esc(s.why)}</div>
          <div class="muted">${e.mode === "factcheck" ? `${s.evidence} passages used` : `${s.verified} claims verified, ${s.rejected} rejected`}</div>
        </div>
        ${/^https:\/\//i.test(s.image || "") ? `<figure><img src="${esc(s.image)}" alt="Image from ${esc(s.domain)}" loading="lazy" referrerpolicy="no-referrer"></figure>` : ""}
      </li>`).join("");
    return `<h3>Sources</h3><ul class="sources">${rows}</ul>`
      + list("Pages that could not be read", e.skipped, (s) => `${esc(s.domain)}: <span class="muted">${esc(s.reason)}</span>`);
  }

  function claimsHtml(e) {
    return list("Verified claims", e.claims, (c) => `<b>[${c.n}]</b> ${esc(c.claim)}
        <div class="muted">Stated by ${c.corroboration} site${c.corroboration === 1 ? "" : "s"}${c.method === "extractive" ? ". Copied directly from the page" : ""}</div>
        <blockquote>${esc(c.quote)}</blockquote>`)
      + list("Data points", e.data_points, (d) => `${esc(d.label)}: <b>${esc(d.value)}</b> ${esc(d.unit)} <span class="muted">${esc(d.domain)}</span>`)
      + list("Claims that failed the checks", e.rejected, (r) => `${esc(r.claim)}<div class="muted">${esc(r.domain)}: ${esc(r.reason)}</div>`)
      + list("Sentences removed from the answer", e.dropped, (d) => `${esc(d.sentence)}<div class="muted">${esc(d.reason)}</div>`);
  }

  function factHtml(e) {
    const c = e.stance_counts || {};
    const evidence = (e.evidence || []).map((x) => `<div class="evidence">
        <b>${esc(cap(x.stance))}</b> <span class="muted">${link(x.url, x.domain)}, score ${esc(x.score)}, weight ${esc(x.weight)}. ${esc(cap(x.why))}</span>
        <blockquote>${esc(x.quote)}</blockquote></div>`).join("");
    return `<div class="verdict"><strong>${esc(e.verdict)}</strong>${cap(esc(e.confidence))} confidence.
        ${c.supports || 0} sites support, ${c.contradicts || 0} contradict, ${c.neutral || 0} neutral.</div>
      <p class="muted">This reflects what the pages say. It is not proof that the claim is true or false.</p>
      <h3>Evidence</h3>${evidence || '<p class="muted">No usable passages were found. Try wording the claim differently.</p>'}`;
  }

  function renderResult(e, box) {
    const id = String(++count);
    let h = "";
    if (e.route === "factcheck") h = factHtml(e);
    else if (e.route === "research") {
      h = e.brief
        ? `<p class="brief">${withCites(e.brief)}</p><p class="muted">${e.brief_mode === "model"
            ? "Written by the model. Every sentence passed the citation check."
            : "The model's draft failed the citation check, so these are the verified claims as written."}</p>`
        : '<p class="muted">No answer passed the checks. Try a more specific question.</p>';
    }
    [...(e.notes || []), ...(e.note ? [e.note] : [])].forEach((n) => { h += `<div class="notice">${esc(n)}</div>`; });
    const names = Object.keys(e.charts || {});
    if (names.length) {
      charts.set(id, e.charts);
      h += `<div class="followups">${names.map((n) => `<button type="button" data-id="${id}" data-chart="${n}">${CHARTS[n] || esc(n)}</button>`).join("")}</div>
            <div class="chartbox" id="chart-${id}" hidden></div>`;
    }
    if (e.route !== "chart") h += sourcesHtml(e) + (e.route === "research" ? claimsHtml(e) : "") + list("Searches used", e.queries, esc);
    box.innerHTML = h;
    box.querySelectorAll("img").forEach((img) => img.addEventListener("error", () => img.closest("figure").remove()));
    if (e.auto_target && e.charts && e.charts[e.auto_target]) drawChart($("#chart-" + id), e.charts[e.auto_target]);
  }

  // ---------- running a question (events are paced so each step is visible) ----------
  function finish() {
    all("#steps li").forEach((li) => { if (!li.className) li.className = "skipped"; });
    stream = null;
    $("#send").disabled = false;
  }
  function send(text) {
    const q = text.trim();
    if (!q || stream) return;
    document.body.classList.add("started");
    $("#rail").hidden = false;
    resetSteps();
    current = document.createElement("article");
    current.className = "answer";
    current.innerHTML = `<h2>${esc(q)}</h2><div><p class="muted">Working on it. A local model can take a minute or more.</p></div>`;
    $("#answers").appendChild(current);
    current.scrollIntoView({behavior: "smooth"});
    $("#input").value = "";
    $("#input").rows = 1;
    $("#send").disabled = true;

    const box = current.lastElementChild, mine = ++run;
    const es = stream = new EventSource(`/api/ask?sid=${encodeURIComponent(SID)}&mode=${mode}&q=${encodeURIComponent(q)}`);
    const push = (e) => {
      chain = chain.then(async () => {
        if (mine !== run) return;
        if (e.type === "step") { setStep(e); await sleep(e.state === "active" ? 80 : 160); }
        else if (e.type === "result") renderResult(e, box);
        else if (e.type === "error") box.innerHTML = `<div class="notice">${esc(e.message)}</div>`;
        else if (e.type === "done") finish();
      }).catch((err) => { box.innerHTML = `<div class="notice">The page could not show this result: ${esc(err.message)}</div>`; finish(); });
    };
    es.onmessage = (m) => { const e = JSON.parse(m.data); if (e.type === "done") es.close(); push(e); };
    es.onerror = () => { es.close(); push({type: "error", message: "Connection lost. Check that the server and Ollama are running, then try again."}); push({type: "done"}); };
  }

  // ---------- wiring ----------
  function setMode(m) {
    mode = m;
    all("[data-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === m)));
    all("#examples ul").forEach((u) => { u.hidden = u.dataset.for !== m; });
    $("#input").placeholder = PLACEHOLDER[m];
    $("#send").textContent = ACTION[m];
  }
  all("[data-mode]").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
  $("#form").addEventListener("submit", (ev) => { ev.preventDefault(); send($("#input").value); });
  $("#input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); send($("#input").value); }
  });
  $("#examples").addEventListener("click", (ev) => { const b = ev.target.closest("button"); if (b) send(b.textContent); });
  $("#answers").addEventListener("click", (ev) => {
    const cite = ev.target.closest(".cite");
    if (cite) {
      ev.preventDefault();
      const row = cite.closest(".answer").querySelector(`.sources li[data-n="${cite.dataset.n}"]`);
      if (row) { row.scrollIntoView({block: "center", behavior: "smooth"}); row.classList.add("flash"); setTimeout(() => row.classList.remove("flash"), 1500); }
      return;
    }
    const b = ev.target.closest("[data-chart]");
    if (b) drawChart($("#chart-" + b.dataset.id), charts.get(b.dataset.id)[b.dataset.chart]);
  });
  $("#reset").addEventListener("click", async () => {
    run++;
    if (stream) stream.close();
    finish();
    $("#answers").innerHTML = "";
    $("#rail").hidden = true;
    document.body.classList.remove("started");
    $("#input").value = "";
    $("#input").rows = 2;
    await fetch(`/api/reset?sid=${encodeURIComponent(SID)}`);
  });

  setMode("research");
})();
