"""Headless-browser fallback for company websites (owner, 1 Dec 2026: "yeah cover letters should be read").

Cover letters often point to an investor page whose list of documents a script fills in (issue log e0edc13baa LICHSGFIN,
cb2dbd83a6 KPIL: the page answers 200 with no transcript link in its HTML), or to a site that refuses plain requests (issue
log d3c0d16b00 IHCL: 403; 46e649b454 NORTHARC: 403; 3a9c2d969b RML: connection reset). This module opens such a page or PDF
in Chromium (Playwright) and returns what a person's browser would see: the page's links after its scripts ran, or the PDF.

Used only where it is switched on: the research packs job (packs.yml sets NARRATIV_BROWSER=1 and installs Playwright with
Chromium). Anywhere else, or when Playwright is missing, every function returns None and the callers keep their plain-HTTP
result. One try per URL per day: each outcome is kept in data/source_cache/doctext/browser.json (the packs job's cache).
"""
import json
import os
from datetime import date
from pathlib import Path

CACHE = Path("data/source_cache/doctext/browser.json")
TIMEOUT_MS = 30_000
_PW: dict = {}


def enabled() -> bool:
    if os.environ.get("NARRATIV_BROWSER") != "1":
        return False
    import importlib.util
    return importlib.util.find_spec("playwright") is not None


def _cache() -> dict:
    if "cache" not in _PW:
        try:
            _PW["cache"] = json.loads(CACHE.read_text()) if CACHE.exists() else {}
        except (ValueError, OSError):
            _PW["cache"] = {}
    return _PW["cache"]


def _save() -> None:
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(_cache()))
    except OSError:
        pass


def tried_today(url: str, kind: str, today: str | None = None) -> dict | None:
    """The outcome of today's try of `url` (kind "links" or "pdf"), None when not tried today."""
    e = _cache().get(f"{kind} {url}")
    return e if e and e.get("date") == (today or str(date.today())) else None


def _context():
    if "ctx" not in _PW:
        import importlib
        pw = importlib.import_module("playwright.sync_api").sync_playwright().start()  # installed by packs.yml only
        br = pw.chromium.launch()
        _PW.update(pw=pw, br=br, ctx=br.new_context(accept_downloads=True, locale="en-IN", user_agent=(
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36")))
    return _PW["ctx"]


def close() -> None:
    """Ends the browser (the packs job calls it once at the end)."""
    for k in ("ctx", "br"):
        try:
            if k in _PW:
                _PW.pop(k).close()
        except Exception:  # noqa: BLE001
            pass
    try:
        if "pw" in _PW:
            _PW.pop("pw").stop()
    except Exception:  # noqa: BLE001
        pass


def links(url: str, today: str | None = None) -> list[tuple[str, str]] | None:
    """[(href, text)] of a page after its scripts ran; None when the browser is off, the page was tried today already and
    failed, or it does not load."""
    if not enabled():
        return None
    t = today or str(date.today())
    done = tried_today(url, "links", t)
    if done is not None:
        return [tuple(x) for x in done.get("links") or []] if done.get("ok") else None
    out, ok, why = None, False, None
    try:
        pg = _context().new_page()
        try:
            r = pg.goto(url, wait_until="networkidle", timeout=TIMEOUT_MS)
            ok = bool(r is not None and r.ok)
            why = None if ok else f"HTTP {r.status if r is not None else 'no response'}"
            if ok:
                out = [(h, (tx or "").strip()[:200]) for h, tx in pg.eval_on_selector_all(
                    "a[href]", "els => els.map(e => [e.href, e.innerText || e.title || ''])")]
        finally:
            pg.close()
    except Exception as e:  # noqa: BLE001
        why = f"{type(e).__name__}: {str(e)[:80]}"
    _cache()[f"links {url}"] = {"date": t, "ok": ok, "links": out or [], **({"why": why} if why else {})}
    _save()
    print(f"[browser] {url[:70]}: {'%d links' % len(out or []) if ok else why}")
    return out if ok else None


def pdf(url: str, today: str | None = None) -> bytes | None:
    """A PDF a site refuses to plain requests, fetched with the browser's own request (its cookies after opening the site's
    home page first); None when the browser is off, tried today already, or still refused."""
    if not enabled():
        return None
    t = today or str(date.today())
    if tried_today(url, "pdf", t) is not None:
        return None  # a PDF that loaded was cached as text by narrativ/packs.py, so only failures come back here
    body, why = None, None
    try:
        from urllib.parse import urlparse
        ctx = _context()
        u = urlparse(url)
        pg = ctx.new_page()
        try:
            pg.goto(f"{u.scheme}://{u.netloc}/", wait_until="domcontentloaded", timeout=TIMEOUT_MS)
        except Exception:  # noqa: BLE001
            pass
        finally:
            pg.close()
        r = ctx.request.get(url, timeout=TIMEOUT_MS, headers={"Referer": f"{u.scheme}://{u.netloc}/"})
        b = r.body() if r.ok else b""
        body = b if b.startswith(b"%PDF") else None
        why = None if body else (f"HTTP {r.status}" if not r.ok else "not a PDF")
    except Exception as e:  # noqa: BLE001
        why = f"{type(e).__name__}: {str(e)[:80]}"
    _cache()[f"pdf {url}"] = {"date": t, "ok": body is not None, **({"why": why} if why else {})}
    _save()
    print(f"[browser] pdf {url[:70]}: {'ok' if body else why}")
    return body
