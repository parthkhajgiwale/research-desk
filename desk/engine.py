"""Engine: agents, routing and the event-streaming research pipeline."""
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from agno.agent import Agent
from agno.models.ollama import Ollama

from . import sources as web
from . import analysis as an
from .charts import build_chart, all_charts

MODEL_ID = os.environ.get("OLLAMA_MODEL", "qwen2.5:1.5b")
MAX_SOURCES = int(os.environ.get("MAX_SOURCES", "6"))


def make_model():
    return Ollama(id=MODEL_ID, options={"temperature": 0})


PLANNER_RULES = [
    "You turn a research question into web search queries.",
    "Output exactly 3 lines. Each line starts with 'Q: ' followed by a short search query of 3 to 10 words.",
    "Cover different angles: the core topic, recent data or statistics, and expert or study findings.",
    "Output nothing else.",
]
EXTRACT_RESEARCH_RULES = [
    "You select evidence from numbered passages. Use ONLY the passages given. Never add outside knowledge.",
    "Output at most 3 lines, each in exactly one of these formats, and nothing else:",
    "FACT S<number> | <one short sentence restating a fact that the passage states>",
    "DATA S<number> | <what is measured, with the year or place> | <number> | <unit>",
    "Choose only passages that help answer the question. Use DATA only when the passage states a number about the topic.",
    "If no passage helps, output exactly: NONE",
]
EXTRACT_FACT_RULES = [
    "You compare numbered passages with a claim. Use ONLY the passages given.",
    "For each passage that is about the claim, output one line in exactly this format:",
    "STANCE S<number> | supports",
    "STANCE S<number> | contradicts",
    "STANCE S<number> | neutral",
    "Use 'supports' only if the passage says the claim is true. Use 'contradicts' only if the passage says the claim is false or states the opposite. Otherwise use 'neutral'.",
    "Output at most 4 lines. If no passage is about the claim, output exactly: NONE",
]
WRITER_RULES = [
    "You write short, neutral research briefs using ONLY the numbered facts you are given.",
    "Write 3 to 6 sentences. End EVERY sentence with the source number in square brackets, like [2].",
    "Never add a fact, number or name that is not in the list. Do not use bullet points.",
]

planner = extractor_r = extractor_f = writer = None
_READY = False
_INIT_LOCK, _AGENT_LOCK = threading.Lock(), threading.Lock()


def init():
    global _READY, planner, extractor_r, extractor_f, writer
    with _INIT_LOCK:
        if _READY:
            return
        planner = Agent(name="Planner", model=make_model(), instructions=PLANNER_RULES)
        extractor_r = Agent(name="Extractor", model=make_model(), instructions=EXTRACT_RESEARCH_RULES)
        extractor_f = Agent(name="Stance Extractor", model=make_model(), instructions=EXTRACT_FACT_RULES)
        writer = Agent(name="Writer", model=make_model(), instructions=WRITER_RULES)
        _READY = True


def ev(node, state, msg=""):
    return {"type": "step", "node": node, "state": state, "msg": msg}


def llm(agent, prompt, errors):
    """Run an agent; on failure record the error and return '' so callers can fall back."""
    try:
        with _AGENT_LOCK:
            out = agent.run(prompt)
        if "error" in str(getattr(out, "status", "")).lower():   # Agno reports failures here, not by raising
            raise RuntimeError(str(out.content))
        return str(out.content or "")
    except Exception as e:
        errors.append(str(e)[:100])
        return ""


# ---------------- planning ----------------
def plan_queries(question, errors):
    raw = llm(planner, f"Research question: {question}", errors)
    qs = []
    for line in raw.splitlines():
        m = re.match(r"^\s*(?:Q\s*[:\-]|\d+[.)])\s*(.+)$", line, re.I)
        if m:
            qy = m.group(1).strip().strip("\"“”'")
            if 6 <= len(qy) <= 120 and qy.lower() not in [x.lower() for x in qs]:
                qs.append(qy)
    method = "model" if qs else "fallback"
    queries = [question[:150]] + [qy for qy in qs if qy.lower() != question.lower()]
    if method == "fallback":
        queries += [question[:120] + " overview", question[:120] + " statistics evidence"]
    return queries[:4], method


def factcheck_queries(claim):
    c = claim.strip().rstrip("?.!")[:140]
    return [c, c + " evidence", c + " fact check", c + " debunked or confirmed"]


def _norm_url(u):
    p = re.sub(r"^https?://(www\.)?", "", u.lower())
    return p.split("#")[0].split("?")[0].rstrip("/")


def select_sources(hits_by_query, limit):
    """Round-robin across queries, drop duplicates and blocked sites, at most 2 pages per domain."""
    chosen, seen, per_domain = [], set(), {}
    lists = list(hits_by_query.values())
    for rank in range(max((len(l) for l in lists), default=0)):
        for l in lists:
            if rank >= len(l):
                continue
            h = l[rank]
            url = h["url"]
            if not url.startswith(("http://", "https://")) or web.is_blocked(url):
                continue
            key, dom = _norm_url(url), an.domain_of(url)
            if key in seen or per_domain.get(dom, 0) >= 2:
                continue
            seen.add(key)
            per_domain[dom] = per_domain.get(dom, 0) + 1
            chosen.append(h)
            if len(chosen) >= limit:
                return chosen
    return chosen


# ====================== parallel phases ======================
def search_phase(queries):
    """Parallel searches. Yields events, returns (hits_by_query, engines)."""
    hits_by_query, engines = {qy: [] for qy in queries}, set()
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(web.search_web, qy, 6): qy for qy in queries}
        for fut in as_completed(futs):
            qy = futs[fut]
            try:
                hits, engine = fut.result()
            except Exception:
                hits, engine = [], "none"
            hits_by_query[qy] = hits
            engines.add(engine)
            yield ev("search", "active", f"{len(hits)} results for “{qy[:34]}”")
    return hits_by_query, engines


def crawl_phase(selected):
    """Parallel polite fetching. Yields events, returns (pages sorted by score, skipped)."""
    pages, skipped = [], []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(web.fetch_page, h["url"]): h for h in selected}
        for fut in as_completed(futs):
            h = futs[fut]
            dom = an.domain_of(h["url"])
            try:
                pg = fut.result()
            except Exception as e:
                pg = {"ok": False, "reason": type(e).__name__}
            if pg["ok"]:
                score, why = an.score_source(pg["url"])
                pages.append({**pg, "title": pg["title"] or h["title"], "domain": an.domain_of(pg["url"]),
                              "score": score, "why": why})
                yield ev("crawl", "active", f"Read {dom}")
            else:
                skipped.append({"url": h["url"], "domain": dom, "reason": pg["reason"]})
                yield ev("crawl", "active", f"Skipped {dom}: {pg['reason']}")
    pages.sort(key=lambda p: -p["score"])
    return pages, skipped


# ====================== extraction and verification ======================
LINE = re.compile(r"^\s*(FACT|DATA|STANCE)\s*[:\-]?\s*S?(\d+)\s*[|:\-]\s*(.+?)\s*$", re.I)


def parse_lines(raw):
    out = []
    for line in raw.splitlines():
        m = LINE.match(line.strip().lstrip("-*• "))
        if m:
            out.append((m.group(1).upper(), int(m.group(2)), m.group(3)))
    return out


def _shown_passages(pg, query, k=8):
    sents = an.split_sentences(pg["text"])
    idx = an.top_passages(sents, query, k)
    return [sents[i] for i in idx]


def extract_research(pg, question, focus, errors):
    """Model picks passage numbers; the quote comes from the page; code verifies every claim."""
    shown = _shown_passages(pg, focus)
    if not shown:
        return None
    listing = "\n".join(f"S{n}: {s}" for n, s in enumerate(shown, 1))
    raw = llm(extractor_r, f"Question: {question}\n\nPassages from {pg['domain']}:\n{listing}", errors)
    parsed = [p for p in parse_lines(raw) if p[0] in ("FACT", "DATA")]
    method = "model"
    if not parsed:                                        # model gave nothing usable: extractive fallback
        method = "extractive"
        parsed = [("FACT", n, s) for n, s in enumerate(shown[:2], 1)]
    page_norm = re.sub(r"\s+", " ", pg["text"])
    facts, data, rejected = [], [], []
    for kind, sid, rest in parsed[:6]:
        if not 1 <= sid <= len(shown):
            rejected.append({"claim": rest[:160], "reason": "pointed at a passage that does not exist", "domain": pg["domain"]})
            continue
        quote = shown[sid - 1]
        if kind == "FACT":
            ok, why = an.verify_claim(rest, quote, page_norm)
            if ok:
                facts.append({"claim": rest.strip(), "quote": quote, "method": method})
            else:
                rejected.append({"claim": rest[:160], "reason": why, "domain": pg["domain"]})
        else:
            parts = [p.strip() for p in rest.split("|")]
            value = an.parse_number(parts[1]) if len(parts) > 1 else None
            if value is None:
                rejected.append({"claim": rest[:160], "reason": "malformed DATA line (no number)", "domain": pg["domain"]})
                continue
            label, unit = parts[0], (parts[2] if len(parts) > 2 else "")
            ok, why = an.verify_claim(f"{label} {parts[1]}", quote, page_norm)
            if ok:
                data.append({"label": label, "value": value, "unit": unit, "quote": quote})
            else:
                rejected.append({"claim": f"{label}: {parts[1]} {unit}".strip(), "reason": why, "domain": pg["domain"]})
    return {"facts": facts, "data": data, "rejected": rejected, "method": method}


def extract_stance(pg, claim, errors):
    shown = _shown_passages(pg, claim)
    if not shown:
        return None
    listing = "\n".join(f"S{n}: {s}" for n, s in enumerate(shown, 1))
    raw = llm(extractor_f, f"Claim: {claim}\n\nPassages from {pg['domain']}:\n{listing}", errors)
    items = []
    for kind, sid, rest in parse_lines(raw):
        if kind != "STANCE" or not 1 <= sid <= len(shown):
            continue
        said = rest.split("|")[0].strip().lower()
        if said not in ("supports", "contradicts", "neutral"):
            continue
        stance, weight, why = an.resolve_stance(said, claim, shown[sid - 1])
        items.append({"quote": shown[sid - 1], "model_said": said, "stance": stance, "weight": weight, "why": why})
    return items[:4]


def build_sources(pages, counts, src_no=None):
    return [{"n": (src_no or {}).get(pg["url"]), "title": pg["title"] or pg["domain"], "url": pg["url"],
             "domain": pg["domain"], "image": pg.get("image", ""), "score": pg["score"], "why": pg["why"], **counts[pg["url"]]} for pg in pages]


def write_brief(question, claims, errors):
    """Writer drafts from verified claims only; the citation check then filters its sentences."""
    per, lines = {}, []
    for c in claims:
        if per.get(c["n"], 0) >= 3 or len(lines) >= 12:
            continue
        per[c["n"]] = per.get(c["n"], 0) + 1
        lines.append(f"[{c['n']}] {c['claim']}")
    raw = llm(writer, f"Question: {question}\n\nVerified facts:\n" + "\n".join(lines), errors)
    support = {}
    for c in claims:
        support[c["n"]] = support.get(c["n"], "") + " " + c["claim"] + " " + c["quote"]
    kept, dropped = an.check_brief(raw, support) if raw else ([], [])
    if len(kept) >= 2:
        return " ".join(kept), "model", dropped
    return an.template_brief(claims), "template", dropped


# ====================== chart requests ======================
CHART_WORDS = re.compile(r"\b(charts?|graphs?|plots?|visuali[sz]e|visuali[sz]ation|pie|donut|doughnut|histogram)\b", re.I)
CHART_ONLY_OK = {"show", "me", "the", "a", "an", "of", "for", "in", "that", "it", "this", "those", "them", "these",
                 "result", "results", "again", "can", "you", "make", "draw", "display", "same", "previous", "last",
                 "one", "as", "visual", "visually", "please", "what", "whats", "is", "are", "how", "about", "and",
                 "on", "with", "using", "over", "time", "by", "year", "years", "sources", "source", "credibility",
                 "reliability", "domains", "domain", "scores", "score", "data", "numbers", "figures", "trend",
                 "trends", "evidence", "verdict", "stance", "values", "statistics", "plot", "bar", "line", "pie",
                 "donut", "doughnut", "column", "stacked"}


def detect_chart(question):
    ql = question.lower()
    wants = bool(CHART_WORDS.search(ql))
    pref = ("doughnut" if re.search(r"\b(pie|donut|doughnut)\b", ql) else
            "line" if re.search(r"\bline\b", ql) else
            "bar" if re.search(r"\b(bar|column|histogram)\b", ql) else None)
    target = None
    if re.search(r"\b(sources?|credibility|reliab\w+|domains?|scores?)\b", ql):
        target = "sources"
    elif re.search(r"\b(data|numbers?|figures?|trends?|over time|by year|statistics|values?)\b", ql):
        target = "data"
    elif re.search(r"\b(evidence|verdict|stance|support\w*|contradict\w*)\b", ql):
        target = "stance"
    return wants, pref, target


def strip_chart_words(question):
    s = re.sub(r"\b(as|in|using|with|into|on)?\s*(a |an |the )?(bar |line |pie |donut |doughnut |column |stacked )?"
               r"(chart|graph|plot)s?\b(\s+(of|for|showing))?", " ", question, flags=re.I)
    s = re.sub(r"\b(plot|visuali[sz]e|graph|chart|pie|donut|doughnut)\b", " ", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" ?.!,")
    return re.sub(r"\b(as|in|using|with|into|on|a|an|the)\s*$", "", s, flags=re.I).strip()


def is_chart_only(clean):
    return all(t in CHART_ONLY_OK for t in re.findall(r"[a-z0-9]+", clean.lower()))


# ====================== the pipeline ======================
def stream(question, state, mode):
    init()
    question = (question or "").strip()
    if not question:
        yield {"type": "error", "message": "Please type a question or a claim."}
        return
    mode = "factcheck" if mode == "factcheck" else "research"
    errors = []

    yield ev("router", "active", "Reading the request")
    wants, pref, target = detect_chart(question)
    clean = (strip_chart_words(question) if wants else question)[:300]

    # Route 0: chart the previous result (no new research)
    if wants and is_chart_only(clean):
        yield ev("router", "done", "Chart request: reuse the previous result")
        last = state.get("last")
        if not last:
            yield {"type": "result", "route": "chart", "question": question, "charts": {},
                   "note": "There is no previous result to chart yet. Run a research question or a fact-check first."}
            return
        yield ev("chart", "active", "Building chart")
        name, spec = build_chart(last, target, pref)
        yield ev("chart", "done" if spec else "skipped", spec["title"] if spec else "Nothing to chart")
        yield {"type": "result", "route": "chart", "question": question,
               "charts": {name: spec} if spec else {}, "auto_target": name,
               "note": None if spec else "The previous result has no data for that chart (for example, no verified numeric data points)."}
        return
    yield ev("router", "done", "Fact-check mode" if mode == "factcheck" else "Research mode")

    # --- planner ---
    if mode == "factcheck":
        yield ev("planner", "active", "Writing queries for and against the claim")
        queries, method = factcheck_queries(clean), "template"
    else:
        yield ev("planner", "active", "Planning search queries")
        queries, method = plan_queries(clean, errors)
    yield ev("planner", "done", f"{len(queries)} queries ({method})")

    # --- searchers (parallel) ---
    yield ev("search", "active", f"Running {len(queries)} searches in parallel")
    hits_by_query, engines = yield from search_phase(queries)
    selected = select_sources(hits_by_query, MAX_SOURCES)
    if not selected:
        yield ev("search", "error", "No results")
        yield {"type": "error", "message": "The searches returned nothing. Check your internet connection; DuckDuckGo may also be rate-limiting, so wait a minute and retry."}
        return
    yield ev("search", "done", f"{len(selected)} page(s) chosen")

    # --- crawler (parallel) ---
    yield ev("crawl", "active", f"Fetching {len(selected)} pages politely")
    pages, skipped = yield from crawl_phase(selected)
    if not pages:
        yield ev("crawl", "error", "No readable pages")
        yield {"type": "error", "message": "None of the pages could be read (blocked, paywalled or script-heavy). Try rephrasing the question."}
        return
    yield ev("crawl", "warn" if skipped else "done", f"{len(pages)} read, {len(skipped)} skipped")

    notes = []
    if any("wikipedia" in e for e in engines):
        notes.append("DuckDuckGo returned little, so Wikipedia results were added.")

    # ================= fact-check branch =================
    if mode == "factcheck":
        evidence, counts = [], {pg["url"]: {"evidence": 0} for pg in pages}
        for pg in pages:
            yield ev("extract", "active", f"{pg['domain']}: comparing passages with the claim")
            items = extract_stance(pg, clean, errors)
            if not items:
                yield ev("verify", "active", f"{pg['domain']}: no usable evidence")
                continue
            for it in items:
                evidence.append({**it, "domain": pg["domain"], "url": pg["url"], "title": pg["title"],
                                 "score": pg["score"]})
            counts[pg["url"]]["evidence"] = len(items)
            n_dir = sum(1 for it in items if it["stance"] != "neutral")
            yield ev("verify", "active", f"{pg['domain']}: {n_dir} of {len(items)} passage(s) have a clear stance")
        yield ev("extract", "done", f"{len(evidence)} passage(s) labelled")
        yield ev("verify", "done", "Stance = model label + code checks")

        yield ev("score", "active", "Scoring sources")
        yield ev("score", "done", f"{len(pages)} source(s) scored")

        yield ev("judge", "active", "Weighing evidence, one vote per domain")
        v = an.judge(evidence)
        yield ev("judge", "warn" if v["label"] in ("Not enough evidence", "Mixed or disputed") else "done",
                 f"{v['label']} ({v['confidence']} confidence)")
        evidence.sort(key=lambda e: -(e["score"] * e["weight"]))
        if errors:
            notes.append(f"The local model failed {len(errors)} time(s) (e.g. {errors[0]}); stance labels may be missing.")
        result = {"type": "result", "route": "factcheck", "mode": "factcheck", "question": question, "claim": clean,
                  "queries": queries, "plan_method": method, "verdict": v["label"], "confidence": v["confidence"],
                  "weights": {"supports": round(v["w_for"], 1), "contradicts": round(v["w_against"], 1)},
                  "stance_counts": v["counts"], "evidence": evidence,
                  "sources": build_sources(pages, counts), "skipped": skipped, "notes": notes,
                  "data_points": [], "claims": [], "rejected": []}
    # ================= research branch =================
    else:
        facts_all, data_all, rejected_all = [], [], []
        counts = {pg["url"]: {"verified": 0, "rejected": 0} for pg in pages}
        focus = " ".join(queries)
        methods = {"model": 0, "extractive": 0}
        for pg in pages:
            yield ev("extract", "active", f"{pg['domain']}: ranking passages, extracting evidence")
            out = extract_research(pg, clean, focus, errors)
            if out is None:
                yield ev("verify", "active", f"{pg['domain']}: no relevant passages")
                continue
            methods[out["method"]] += 1
            for f in out["facts"]:
                facts_all.append({**f, "url": pg["url"], "domain": pg["domain"], "title": pg["title"], "score": pg["score"]})
            for d in out["data"]:
                data_all.append({**d, "url": pg["url"], "domain": pg["domain"]})
            rejected_all += out["rejected"]
            nv, nr = len(out["facts"]) + len(out["data"]), len(out["rejected"])
            counts[pg["url"]] = {"verified": nv, "rejected": nr}
            yield ev("verify", "warn" if nr else "active", f"{pg['domain']}: {nv} verified, {nr} rejected")
        yield ev("extract", "done", f"model on {methods['model']} page(s), extractive on {methods['extractive']}")
        total_v = len(facts_all) + len(data_all)
        yield ev("verify", "warn" if rejected_all else "done", f"{total_v} verified, {len(rejected_all)} rejected")

        yield ev("score", "active", "Merging duplicates and counting corroboration")
        claims = an.corroborate_dedupe(facts_all)
        top = max((c["corroboration"] for c in claims), default=0)
        yield ev("score", "done", f"{len(claims)} distinct claim(s); best corroboration: {top} domain(s)")

        src_no = {}
        for pg in pages:
            if any(c["url"] == pg["url"] for c in claims):
                src_no[pg["url"]] = len(src_no) + 1
        for c in claims:
            c["n"] = src_no[c["url"]]

        brief, brief_mode, dropped = None, None, []
        if claims:
            yield ev("writer", "active", "Drafting the brief from verified facts only")
            brief, brief_mode, dropped = write_brief(clean, claims, errors)
            yield ev("writer", "done", "Draft ready" if brief_mode == "model" else "Model draft unusable: template used")
            yield ev("cite", "active", "Checking every sentence against its cited source")
            yield ev("cite", "warn" if dropped or brief_mode == "template" else "done",
                     f"{len(dropped)} sentence(s) dropped" + ("; template brief used" if brief_mode == "template" else ""))
        else:
            notes.append("No claim survived verification, so there is nothing to summarize. Try a more specific question.")
        if methods["extractive"] and not methods["model"]:
            notes.append("The model produced no usable output, so claims are extractive (sentences taken from the pages).")
        if errors:
            notes.append(f"The local model failed {len(errors)} time(s) (e.g. {errors[0]}); fallbacks were used.")

        data_out = [{"label": d["label"], "value": d["value"], "unit": d["unit"], "domain": d["domain"],
                     "n": src_no.get(d["url"])} for d in data_all]
        result = {"type": "result", "route": "research", "mode": "research", "question": question,
                  "queries": queries, "plan_method": method, "brief": brief, "brief_mode": brief_mode,
                  "dropped": dropped, "sources": build_sources(pages, counts, src_no), "skipped": skipped,
                  "claims": [{"n": c["n"], "claim": c["claim"], "quote": c["quote"], "domain": c["domain"],
                              "corroboration": c["corroboration"], "method": c["method"]} for c in claims],
                  "rejected": rejected_all[:30], "data_points": data_out, "evidence": [],
                  "stance_counts": None, "notes": notes}

    # --- chart ---
    yield ev("chart", "active", "Preparing graphs")
    result["charts"] = all_charts(result)
    result["auto_target"] = None
    if wants:
        name, spec = build_chart(result, target, pref)
        if spec:
            result["charts"][name] = spec
            result["auto_target"] = name
        else:
            result["notes"].append("There is no verified data for the graph you asked for.")
    yield ev("chart", "done" if result["charts"] else "skipped",
             f"{len(result['charts'])} graph(s) available" if result["charts"] else "No chartable data")
    state["last"] = result
    yield result
