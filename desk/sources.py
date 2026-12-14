"""Web search and polite crawling. Plain code: no LLM involved."""
import html as htmllib
import ipaddress
import re
import socket
import threading
import time
from urllib import robotparser
from urllib.parse import urljoin, urlparse, quote

import requests

UA = "ResearchDeskBot/1.0 (educational project; obeys robots.txt)"
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"}
TIMEOUT = 8
MAX_BYTES = 1_500_000
MAX_TEXT = 60_000
BLOCKED = ("facebook.com", "instagram.com", "twitter.com", "x.com", "tiktok.com",
           "pinterest.com", "linkedin.com", "youtube.com", "youtu.be", "reddit.com")


def host_of(url):
    return urlparse(url).netloc.lower().split(":")[0]


def is_blocked(url):
    h = host_of(url)
    return any(h == b or h.endswith("." + b) for b in BLOCKED)


def is_public_host(host):
    """SSRF guard: every address the host resolves to must be public."""
    try:
        infos = socket.getaddrinfo(host, None)
        return bool(infos) and all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)
    except (OSError, ValueError):
        return False


# ---------------- search ----------------
def _ddgs_class():
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    return DDGS


def search_wikipedia(query, n=3):
    try:
        r = requests.get("https://en.wikipedia.org/w/api.php", headers=HEADERS, timeout=TIMEOUT,
                         params={"action": "query", "list": "search", "srsearch": query,
                                 "srlimit": n, "format": "json"})
        return [{"title": it["title"],
                 "url": "https://en.wikipedia.org/wiki/" + quote(it["title"].replace(" ", "_")),
                 "snippet": re.sub(r"<.*?>", "", it.get("snippet", ""))}
                for it in r.json()["query"]["search"]]
    except Exception:
        return []


def search_web(query, n=6):
    """Returns (hits, engine). Falls back to Wikipedia when DuckDuckGo gives little or nothing."""
    hits, engine = [], "duckduckgo"
    try:
        for r in _ddgs_class()().text(query, max_results=n):
            url = r.get("href") or r.get("url") or ""
            if url:
                hits.append({"title": r.get("title", ""), "url": url, "snippet": r.get("body", "")})
    except Exception:
        hits = []
    if len(hits) < 2:
        wiki = search_wikipedia(query, 3)
        if wiki:
            engine = "duckduckgo+wikipedia" if hits else "wikipedia"
            hits += wiki
        elif not hits:
            engine = "none"
    return hits, engine


# ---------------- robots.txt and politeness ----------------
_ROBOTS, _RLOCK = {}, threading.Lock()
_LAST, _LAST_LOCK = {}, threading.Lock()


def allowed(url):
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    with _RLOCK:
        rp = _ROBOTS.get(base)
    if rp is None:
        rp = robotparser.RobotFileParser()
        try:
            resp = requests.get(base + "/robots.txt", headers=HEADERS, timeout=4)
            if resp.status_code == 200:
                rp.parse(resp.text.splitlines())
            elif resp.status_code in (401, 403):
                rp.disallow_all = True
            else:
                rp.allow_all = True
        except Exception:
            rp.allow_all = True
        with _RLOCK:
            _ROBOTS[base] = rp
    return rp.can_fetch(UA, url)


def _polite_wait(host, gap=1.0):
    with _LAST_LOCK:
        now = time.time()
        start = max(now, _LAST.get(host, 0))
        _LAST[host] = start + gap
    if start > now:
        time.sleep(start - now)


# ---------------- fetching ----------------
def extract_text(page_html, url=None):
    try:
        import trafilatura
        text = trafilatura.extract(page_html, url=url, include_comments=False, include_tables=False)
        if text:
            return text
    except Exception:
        pass
    stripped = re.sub(r"(?is)<(script|style|noscript|header|footer|nav).*?</\1>", " ", page_html)
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"(?s)<[^>]+>", " ", stripped)))


def lead_image(page_html, base):
    """The page's own share image (og:image), https only. Empty string when there is none."""
    for tag in re.findall(r"(?is)<meta\b[^>]*>", page_html):
        if re.search(r"""(?i)(property|name)\s*=\s*["'](og:image|twitter:image)["']""", tag):
            m = re.search(r"""(?is)\bcontent\s*=\s*["'](.*?)["']""", tag)
            if m and m.group(1).strip():
                url = urljoin(base, htmllib.unescape(m.group(1).strip()))
                if url.startswith("https://"):
                    return url
    return ""


def fetch_page(url):
    """Returns {"ok": True, url, title, text} or {"ok": False, "reason": ...}."""
    def fail(reason):
        return {"ok": False, "reason": reason}

    current = url
    for _ in range(4):                                   # manual redirects: re-check every hop
        if urlparse(current).scheme not in ("http", "https"):
            return fail("unsupported URL")
        if is_blocked(current):
            return fail("social/video site (not crawled)")
        host = host_of(current)
        if not is_public_host(host):
            return fail("not a public host")
        if not allowed(current):
            return fail("blocked by robots.txt")
        _polite_wait(host)
        try:
            r = requests.get(current, headers=HEADERS, timeout=TIMEOUT, stream=True, allow_redirects=False)
        except Exception as e:
            return fail(type(e).__name__)
        with r:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                current = urljoin(current, r.headers["location"])
                continue
            if r.status_code != 200:
                return fail(f"HTTP {r.status_code}")
            if "html" not in r.headers.get("content-type", "").lower():
                return fail("not an HTML page")
            raw = b""
            for chunk in r.iter_content(65536):
                raw += chunk
                if len(raw) > MAX_BYTES:
                    break
            page_html = raw.decode(r.encoding or "utf-8", errors="ignore")
        text = extract_text(page_html, current)
        if not text or len(text) < 400:
            return fail("too little readable text (paywall or script-heavy page)")
        m = re.search(r"(?is)<title[^>]*>(.*?)</title>", page_html)
        title = htmllib.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
        return {"ok": True, "url": current, "title": title, "text": text[:MAX_TEXT],
                "image": lead_image(page_html, current)}
    return fail("too many redirects")
