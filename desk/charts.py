"""Chart specs (Chart.js-friendly) built from a result dict. Deterministic."""
import re

YEAR = re.compile(r"\b(?:19|20)\d{2}\b")


def _spec(kind, labels, datasets, x, y, title, signed=False):
    return {"type": kind, "labels": labels, "datasets": datasets,
            "x_label": x, "y_label": y, "title": title, "signed": signed}


def sources_chart(r, pref=None):
    rows = r.get("sources") or []
    if len(rows) < 2:
        return None
    labels = [s["domain"] for s in rows]
    scores = [s["score"] for s in rows]
    if pref == "doughnut":
        return _spec("doughnut", labels, [{"label": "Credibility score", "data": scores, "hidden": False}],
                     "", "", "Source credibility")
    extra = [s.get("verified", s.get("evidence", 0)) for s in rows]
    return _spec("line" if pref == "line" else "bar", labels,
                 [{"label": "Credibility score (0-100)", "data": scores, "hidden": False},
                  {"label": "Verified items", "data": extra, "hidden": True}],
                 "Source", "Score", "Source credibility (deterministic rubric)")


def data_chart(r, pref=None):
    pts = r.get("data_points") or []
    if len(pts) < 3:
        return None
    groups = {}
    for p in pts:
        groups.setdefault((p.get("unit") or "").lower(), []).append(p)
    unit, grp = max(groups.items(), key=lambda kv: len(kv[1]))
    if len(grp) < 3:
        return None
    yrs = [YEAR.search(p["label"]) for p in grp]
    if sum(1 for y in yrs if y) >= max(3, 0.7 * len(grp)):
        by_year = {}
        for p, y in zip(grp, yrs):
            if y:
                by_year.setdefault(int(y.group(0)), p)          # first = highest-scored source
        years = sorted(by_year)
        if len(years) >= 3:
            return _spec(pref if pref in ("bar", "line") else "line", [str(y) for y in years],
                         [{"label": unit or "value", "data": [by_year[y]["value"] for y in years], "hidden": False}],
                         "Year", unit or "Value", "Verified data points over time")
    labels = [p["label"][:38] for p in grp]
    values = [p["value"] for p in grp]
    kind = pref if pref in ("bar", "line") else "bar"
    if pref == "doughnut" and len(grp) <= 8 and all(v >= 0 for v in values):
        kind = "doughnut"
    return _spec(kind, labels, [{"label": unit or "value", "data": values, "hidden": False}],
                 "Data point", unit or "Value", "Verified data points")


def stance_chart(r, pref=None):
    best = {}
    for e in r.get("evidence") or []:
        if e["stance"] == "neutral":
            continue
        v = e["score"] * e["weight"]
        if e["domain"] not in best or v > best[e["domain"]][1]:
            best[e["domain"]] = (e["stance"], v)
    if not best:
        return None
    if pref == "doughnut":
        c = r.get("stance_counts") or {}
        labels = [k for k in ("supports", "contradicts", "neutral") if c.get(k)]
        return _spec("doughnut", labels, [{"label": "Domains", "data": [c[k] for k in labels], "hidden": False}],
                     "", "", "Evidence by stance (one vote per domain)")
    labels = list(best)
    values = [round(v if s == "supports" else -v, 1) for s, v in best.values()]
    return _spec("bar", labels, [{"label": "Weighted evidence (+ supports, - contradicts)", "data": values, "hidden": False}],
                 "Source", "Weighted score", "Evidence for and against", signed=True)


BUILDERS = {"data": data_chart, "stance": stance_chart, "sources": sources_chart}


def build_chart(r, target=None, pref=None):
    """Returns (name, spec). With no target, the first chart that has data wins."""
    for name in ([target] if target in BUILDERS else list(BUILDERS)):
        spec = BUILDERS[name](r, pref)
        if spec:
            return name, spec
    return None, None


def all_charts(r):
    return {name: spec for name, fn in BUILDERS.items() if (spec := fn(r, None))}
