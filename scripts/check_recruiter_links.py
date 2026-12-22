"""Re-verify every link in data/recruiters.json (agency branch, team and specialist-desk pages).

    python scripts/check_recruiter_links.py              # report only (uses the cache for links checked lately)
    python scripts/check_recruiter_links.py --fresh      # ignore the cache
    python scripts/check_recruiter_links.py --write      # also stamp 'verified' on good entries, 'broken' on bad ones

A link passes when it answers 2xx after redirects, the page has a <title>, the title is not a soft-404
('Page not found', bot wall), and it is not a search page (no LinkedIn / Google / Indeed, no ?q= / ?location=).
Polite: at most 3 sites at once, one request at a time per site with a pause, a clear user agent. Results are
cached in data/recruiter_link_cache.json (url -> status, title, date) so a re-run only fetches what is stale.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from recruiters import is_search_url  # noqa: E402

UA = "JobElf/1.0 (job search agent)"
DATA = ROOT / "data" / "recruiters.json"
CACHE = ROOT / "data" / "recruiter_link_cache.json"
PAUSE = 1.0        # seconds between two requests to the same site
MAX_SITES = 3      # sites fetched at the same time
MAX_AGE_DAYS = 7   # a cached result older than this is fetched again
DEADLINE = 30.0    # seconds for one whole request, body included
_SOFT_404 = re.compile(r"not found|\b404\b|just a moment|access (?:to this page has been )?denied|attention required|"
                       r"page (?:cannot|could not) be found|no longer available", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_host_last: dict[str, float] = {}
_cache_lock = threading.Lock()


def _judge(status: int, final: str, title: str, url: str) -> str:
    if is_search_url(url) or is_search_url(final):
        return "search page"
    if not 200 <= status < 300:
        return f"HTTP {status}"
    if not title:
        return "no title"
    if _SOFT_404.search(title):
        return "soft 404"
    return ""


def check_url(url: str, timeout: float = 15.0) -> dict:
    """-> {ok, status, final, title, why, checked}. One GET; follows redirects. Caller keeps one site serial."""
    host = urllib.parse.urlsplit(url).netloc
    wait = PAUSE - (time.monotonic() - _host_last.get(host, 0.0))
    if wait > 0:
        time.sleep(wait)
    status, final, body = 0, url, b""
    today = dt.date.today().isoformat()
    if is_search_url(url):
        return {"ok": False, "status": 0, "final": url, "title": "", "why": "search page", "checked": today}
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,*/*;q=0.8",
                                                   "Accept-Language": "en-GB,en;q=0.9"})
        start = time.monotonic()
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, final = r.status, r.geturl()
            while len(body) < 400_000 and time.monotonic() - start < DEADLINE:
                chunk = r.read(65_536)
                if not chunk:
                    break
                body += chunk
    except urllib.error.HTTPError as e:
        status, final = e.code, e.geturl() or url
    except Exception as e:  # network error, timeout, TLS
        _host_last[host] = time.monotonic()
        if "CERTIFICATE_VERIFY_FAILED" not in str(e):
            return {"ok": False, "status": 0, "final": url, "title": "", "why": type(e).__name__, "checked": today}
        # a site that sends an incomplete certificate chain: browsers fetch the missing piece, Python can't.
        # Ask the system curl (macOS keychain) instead, still fully verified.
        status, final, body = _curl(url, timeout)
    _host_last[host] = time.monotonic()
    m = _TITLE.search(body.decode("utf-8", "ignore"))
    title = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    title = title.replace("&amp;", "&").replace("&#39;", "'").replace("&#x27;", "'")
    why = _judge(status, final, title, url)
    return {"ok": not why, "status": status, "final": final, "title": title[:120], "why": why, "checked": today}


def _curl(url: str, timeout: float) -> tuple[int, str, bytes]:
    import subprocess
    try:
        p = subprocess.run(["curl", "-sL", "--max-time", str(int(DEADLINE)), "-A", UA, "-w", "\n%{http_code} %{url_effective}",
                            url], capture_output=True, timeout=DEADLINE + 5)
    except (OSError, subprocess.SubprocessError):
        return 0, url, b""
    body, _, tail = p.stdout.rpartition(b"\n")
    code, _, final = tail.decode("utf-8", "ignore").partition(" ")
    return (int(code) if code.isdigit() else 0), final or url, body[:400_000]


def load_cache(path: Path = CACHE) -> dict[str, dict]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _fresh(r: dict | None) -> bool:
    if not r or not r.get("checked"):
        return False
    try:
        age = (dt.date.today() - dt.date.fromisoformat(r["checked"])).days
    except ValueError:
        return False
    return age <= MAX_AGE_DAYS and r.get("why") not in ("URLError", "TimeoutError", "timeout", "RemoteDisconnected",
                                                         "HTTP 429", "HTTP 503")


def check_many(urls, *, cache_path: Path | None = CACHE, fresh: bool = False, log=None) -> dict[str, dict]:
    """[url] -> {url: result}. Cached results younger than MAX_AGE_DAYS are reused; the rest are fetched, one
    worker per site and at most MAX_SITES sites at once, and saved to the cache as they come in."""
    cache = load_cache(cache_path) if cache_path else {}
    out = {u: cache[u] for u in urls if not fresh and _fresh(cache.get(u))}
    todo: dict[str, list[str]] = {}
    for u in urls:
        if u not in out:
            todo.setdefault(urllib.parse.urlsplit(u).netloc, []).append(u)
    if log:
        log(f"{len(out)} cached, {sum(map(len, todo.values()))} to fetch from {len(todo)} sites")

    def run(host_urls: list[str]) -> None:
        for u in host_urls:
            r = check_url(u)
            with _cache_lock:
                out[u] = cache[u] = r
                if cache_path and len(cache) % 20 == 0:
                    cache_path.write_text(json.dumps(cache, indent=0, sort_keys=True))

    with ThreadPoolExecutor(max_workers=MAX_SITES) as pool:
        list(pool.map(run, sorted(todo.values(), key=len, reverse=True)))
    if cache_path:
        cache_path.write_text(json.dumps(cache, indent=0, sort_keys=True))
    return out


def entry_urls(e: dict) -> list[str]:
    return [e[k] for k in ("link", "office_url", "contact_url") if e.get(k)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true", help="update verified/broken flags in data/recruiters.json")
    ap.add_argument("--fresh", action="store_true", help="ignore cached results")
    ap.add_argument("--path", default=str(DATA))
    args = ap.parse_args(argv)
    path = Path(args.path)
    data = json.loads(path.read_text())
    pages = [u for v in (data.get("profession_pages") or {}).values() if isinstance(v, dict) for u in v.values()]
    urls = list(dict.fromkeys([u for e in data["entries"] for u in entry_urls(e)] + pages))
    res = check_many(urls, fresh=args.fresh, log=lambda m: print(m, file=sys.stderr))
    bad = {u: r for u, r in res.items() if not r["ok"]}
    for u, r in sorted(bad.items()):
        print(f"FAIL {r['why']:<22} {u}  [{r['title'][:60]}]")
    if args.write:
        for e in data["entries"]:
            r = res[e["link"]]
            if r["ok"]:
                e["verified"] = r["checked"]
                e.pop("broken", None)
            else:
                e["broken"] = r["why"]
            for k in ("office_url", "contact_url"):  # a dead side page is dropped; the entry stays
                if e.get(k) and k != "link" and not res[e[k]]["ok"] and e[k] != e["link"]:
                    e[k] = None
        data["verified"] = dt.date.today().isoformat()
        path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(urls) - len(bad)}/{len(urls)} links OK", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
