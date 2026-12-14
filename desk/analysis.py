"""All deterministic checks: passage ranking, claim verification, scoring, stance, judge, brief check."""
import re
from urllib.parse import urlparse

STOP = set("""a an the of to in on for and or is are was were be been being by with as at from that this these
those it its into than then so such not no can could should would will may might has have had do does did
which who whom what when where why how about over under between during after before more most less least
very also their there they them he she his her we our you your i if but""".split())
NUM = re.compile(r"\d[\d,]*\.?\d*")


def domain_of(url):
    return urlparse(url).netloc.lower().split(":")[0].removeprefix("www.")


def tokens(text):
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) >= 2]


def _stems(text):                       # 5-letter prefixes: robust to plurals and verb endings
    return {w[:5] for w in tokens(text)}


def _jac(a, b):
    sa, sb = _stems(a), _stems(b)
    return len(sa & sb) / len(sa | sb) if (sa | sb) else 0.0


def split_sentences(text, min_len=50, max_len=420):
    text = re.sub(r"\s+", " ", text)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", text)
    return [p.strip() for p in parts if min_len <= len(p.strip()) <= max_len]


def top_passages(sentences, query, k=8):
    """Indices (document order) of the k sentences that best overlap the query terms."""
    q = set(tokens(query))
    scored = []
    for i, s in enumerate(sentences):
        overlap = len(q & set(tokens(s)))
        if overlap:
            scored.append((overlap / (len(q) ** 0.5) + (0.3 if re.search(r"\d", s) else 0), i))
    scored.sort(reverse=True)
    return sorted(i for _, i in scored[:k])


# ---------------- numbers and claim verification ----------------
def numbers(text):
    out = set()
    for x in NUM.findall(text):
        try:
            out.add(f"{float(x.replace(',', '').rstrip('.')):g}")
        except ValueError:
            pass
    return out


def parse_number(s):
    m = NUM.search(s or "")
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "").rstrip("."))
    except ValueError:
        return None


def verify_claim(claim, quote, page_text=None, min_cov=0.6):
    """The quote must be on the page, every number in the claim must be in the quote,
    and most of the claim's key terms must appear in the quote."""
    if page_text is not None and re.sub(r"\s+", " ", quote) not in page_text:
        return False, "quote not found on the fetched page"
    missing = numbers(claim) - numbers(quote)
    if missing:
        return False, "number(s) not in the quote: " + ", ".join(sorted(missing))
    ct = _stems(claim)
    if not ct:
        return False, "empty claim"
    cov = len(ct & _stems(quote)) / len(ct)
    if cov < min_cov:
        return False, f"only {cov:.0%} of the claim's key terms appear in the quote"
    return True, "ok"


# ---------------- source credibility rubric ----------------
HIGH = ("nature.com", "science.org", "nih.gov", "who.int", "un.org", "worldbank.org", "oecd.org", "nasa.gov",
        "noaa.gov", "cdc.gov", "europa.eu", "arxiv.org", "jstor.org", "sciencedirect.com", "springer.com",
        "thelancet.com", "nejm.org", "bmj.com", "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk",
        "economist.com", "nytimes.com", "washingtonpost.com", "theguardian.com", "britannica.com",
        "iea.org", "imf.org", "ft.com", "wsj.com", "pewresearch.org", "mayoclinic.org", "nationalgeographic.com")
LOW = ("medium.com", "substack.com", "blogspot.com", "wordpress.com", "quora.com", "tumblr.com",
       "wixsite.com", "weebly.com", "answers.com", "ehow.com")


def _on(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)


def score_source(url):
    """Deterministic 0-100 score and the reason. A rubric, not a measure of truth."""
    host = domain_of(url)
    if host.endswith(".gov") or ".gov." in host or host.endswith(".mil"):
        s, why = 90, "government site"
    elif host.endswith(".edu") or ".edu." in host or ".ac." in host:
        s, why = 85, "academic institution"
    elif host.endswith(".int"):
        s, why = 85, "intergovernmental body"
    elif _on(host, HIGH):
        s, why = 80, "established publisher or institution"
    elif _on(host, ("wikipedia.org",)):
        s, why = 60, "encyclopedia (tertiary source)"
    elif _on(host, LOW):
        s, why = 25, "self-published platform"
    elif host.endswith(".org"):
        s, why = 55, "organisation site (.org)"
    else:
        s, why = 45, "unknown site"
    if not url.startswith("https"):
        s -= 5
        why += ", not HTTPS"
    return s, why


# ---------------- claims: dedupe and corroboration ----------------
def corroborate_dedupe(claims):
    """Merge near-identical claims, then count how many independent domains state similar things."""
    kept = []
    for c in sorted(claims, key=lambda c: -c["score"]):
        c["_d"] = {c["domain"]}
        for k in kept:
            if _jac(c["claim"], k["claim"]) >= 0.8:
                k["_d"].add(c["domain"])
                break
        else:
            kept.append(c)
    for a in kept:
        for b in kept:
            if a is not b and _jac(a["claim"], b["claim"]) >= 0.45:
                a["_d"].add(b["domain"])
    for k in kept:
        k["corroboration"] = len(k.pop("_d"))
    return kept


# ---------------- fact-check: stance and judge ----------------
CONTRA = re.compile(r"\b(false|myth|myths|debunk\w*|no evidence|not true|incorrect|misleading|disproven|disproved|"
                    r"refut\w*|unfounded|baseless|contrary to|no link|no connection|does not|do not|did not|"
                    r"cannot|not supported|inaccurate|isn't|aren't|doesn't|don't)\b", re.I)


def resolve_stance(model_said, claim, quote):
    """Combine the model's label with code checks. When unsure, the answer is neutral."""
    ct, qt = _stems(claim), _stems(quote)
    cov = len(ct & qt) / len(ct) if ct else 0
    if cov < 0.4:
        return "neutral", 0.0, f"off-topic ({cov:.0%} term overlap)"
    cue = bool(CONTRA.search(quote))
    if model_said == "supports":
        if cue:
            return "neutral", 0.0, "model said supports, but the passage contains negating language"
        return "supports", 1.0, "on-topic, no negating language"
    if model_said == "contradicts":
        if cue:
            return "contradicts", 1.0, "model said contradicts and the passage contains negating language"
        return "contradicts", 0.5, "model said contradicts; no explicit negation, so half weight"
    return "neutral", 0.0, "model said neutral"


def judge(evidence):
    """One vote per domain, weighted by source score. Needs two independent domains with a clear stance."""
    best = {}
    for e in evidence:
        if e["stance"] == "neutral":
            continue
        val = e["score"] * e["weight"]
        d = e["domain"]
        if d not in best or val > best[d]["val"]:
            best[d] = {"stance": e["stance"], "val": val, "score": e["score"]}
    all_domains = {e["domain"] for e in evidence}
    w_for = sum(b["val"] for b in best.values() if b["stance"] == "supports")
    w_against = sum(b["val"] for b in best.values() if b["stance"] == "contradicts")
    n_for = sum(1 for b in best.values() if b["stance"] == "supports")
    n_against = sum(1 for b in best.values() if b["stance"] == "contradicts")
    counts = {"supports": n_for, "contradicts": n_against, "neutral": len(all_domains) - n_for - n_against}
    base = {"w_for": w_for, "w_against": w_against, "counts": counts}
    if n_for + n_against < 2 or (w_for + w_against) == 0:
        return {**base, "label": "Not enough evidence", "confidence": "low"}
    ratio = w_for / (w_for + w_against)
    label = ("Supported by sources" if ratio >= 0.75
             else "Contradicted by sources" if ratio <= 0.25 else "Mixed or disputed")
    strength = max(ratio, 1 - ratio)
    avg = sum(b["score"] for b in best.values()) / len(best)
    n = n_for + n_against
    conf = "high" if (n >= 4 and strength >= 0.85 and avg >= 70) else "moderate" if (n >= 3 and strength >= 0.7) else "low"
    return {**base, "label": label, "confidence": conf}


# ---------------- writer output check ----------------
def check_brief(text, support_by_src):
    """Keep only sentences that cite a real source and whose numbers and terms appear in that source's claims."""
    text = re.sub(r"(?m)^\s*(?:[-*\u2022]|\d+[.)])\s+", "", text.strip())
    text = re.sub(r"([.!?])\s*((?:\[\d+\]\s*)+)", lambda m: " " + m.group(2).strip() + m.group(1), text)
    kept, dropped = [], []
    for s in re.split(r"(?<=[.!?])\s+", text):
        s = s.strip()
        body = re.sub(r"\[\d+\]", "", s).strip()
        if len(body) < 20:
            continue
        cites = [int(x) for x in re.findall(r"\[(\d+)\]", s)]
        if not cites:
            dropped.append({"sentence": s, "reason": "no source cited"}); continue
        if any(c not in support_by_src for c in cites):
            dropped.append({"sentence": s, "reason": "cites a source that does not exist"}); continue
        support = " ".join(support_by_src[c] for c in cites)
        miss = numbers(body) - numbers(support)
        if miss:
            dropped.append({"sentence": s, "reason": "numbers not found in the cited source: " + ", ".join(sorted(miss))}); continue
        bt = _stems(body)
        cov = len(bt & _stems(support)) / len(bt) if bt else 0
        if cov < 0.5:
            dropped.append({"sentence": s, "reason": f"only {cov:.0%} of its terms appear in the cited source"}); continue
        kept.append(s)
    return kept, dropped


def template_brief(claims, limit=5):
    return " ".join(f"{c['claim'].rstrip('.')} [{c['n']}]." for c in claims[:limit])
