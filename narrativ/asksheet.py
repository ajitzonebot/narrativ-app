"""The phone's numbers sheet for Ask Narrativ.ai (owner, 1 Dec 2026: "lets add more questions to nano only"; "build 1-4").

docs/data/ask_sheet.json holds, for every stock with a page (docs/data/fin/<symbol>.json), the figures Ask filters and answers
with on the phone: "ROCE above 20", "P/E under 15", "near the 52-week low", "what is its ROE". The figures are copied from the
stock's page as the daily run wrote them (same values, same rounding); nothing is computed here except the distance of today's
price from the 52-week high and low (picks.json price against the page's hi52 / lo52).

    {"v": 1, "date": "2026-12-01", "cols": ["pe", "pb", ...], "defs": {"pe": "Market cap ÷ profit (last 4 quarters)", ...},
     "rows": {"CAPLIPOINT.NS": [22.6, 4.0, ...], ...}}

A value is null when the page has none or marks it not meaningful ("nm"). `defs` is each figure's formula as the pages state it
(metrics[k].f), for "what is ROCE". The app knows each column by its key (AskMetrics in the app); an unknown key is ignored.

    python -m narrativ.asksheet          # rebuild from docs/data (picks.json + fin/)
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path("docs/data")

# sheet key -> metrics key in fin/<symbol>.json
METRIC_COLS = {
    "pe": "pe", "pb": "pb", "ev_ebitda": "ev_ebitda", "peg": "peg", "roe": "roe_pct", "roce": "roce_pct", "roce3y": "roce_3y_avg_pct",
    "de": "de", "nde": "net_debt_ebitda", "icov": "interest_cover", "cur": "current_ratio", "netcash": "net_cash_pct_mcap",
    "margin": "ebitda_margin_pct", "margin_q": "ebitda_margin_q_pct", "rev_yoy": "rev_yoy_pct", "pat_yoy": "pat_yoy_pct",
    "rev_ttm_g": "rev_ttm_growth_pct", "pat_ttm_g": "pat_ttm_growth_pct", "rev_3y": "rev_cagr_3y_pct", "pat_3y": "pat_cagr_3y_pct",
    "eps_3y": "eps_cagr_3y_pct", "cfo": "cfo_to_ebitda_pct", "fcfy": "fcf_yield_pct", "capex": "capex_pct_rev",
    "recv": "receivable_days", "invd": "inventory_days", "oi": "other_income_pct_pbt", "dil": "dilution_3y_pct",
    "cwip": "cwip_pct_ppe", "rev_cr": "revenue_ttm_cr", "pat_cr": "pat_ttm_cr",
}
# sheet key -> stock key in fin/<symbol>.json
STOCK_COLS = {"hi52": "hi52", "lo52": "lo52", "ret3m": "ret_3m", "ret6m": "ret_6m", "d200": "dist200", "rs": "rs_pct",
              "inst": "inst_pct", "ind_pe": "ind_pe"}
# promoter holding (latest filing), its change over the last quarter and delivery share (exchange data on the page)
EXTRA_COLS = ["prom", "prom_chg", "deliv", "from_hi", "from_lo"]
COLS = list(METRIC_COLS) + list(STOCK_COLS) + EXTRA_COLS


def _num(x) -> float | None:
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x) if x == x else None  # NaN -> None
    if isinstance(x, dict):
        return None if x.get("nm") else _num(x.get("v"))
    return None


def _pct_from(price: float | None, ref: float | None) -> float | None:
    if price is None or ref is None or ref <= 0:
        return None
    return round((price / ref - 1) * 100, 1)


def row(det: dict, price: float | None) -> list:
    """One stock's sheet row in COLS order, from its page (fin/<symbol>.json) and today's price (picks.json p)."""
    m, st = det.get("metrics") or {}, det.get("stock") or {}
    ex = st.get("exchange") or {}
    prom = st.get("promoter") or []
    last = prom[-1] if prom and isinstance(prom[-1], dict) else {}
    out = [_num(m.get(k)) for k in METRIC_COLS.values()] + [_num(st.get(k)) for k in STOCK_COLS.values()]
    out += [_num(last.get("promoter_pct")), _num(ex.get("promoter_chg_qoq")), _num(ex.get("delivery_pct_1m")),
            _pct_from(price, _num(st.get("hi52"))), _pct_from(price, _num(st.get("lo52")))]
    return out


def defs(dets: dict) -> dict:
    """Each metric column's formula as the pages state it (the first page that has one)."""
    out = {}
    for key, mk in METRIC_COLS.items():
        for det in dets.values():
            f = ((det.get("metrics") or {}).get(mk) or {})
            if isinstance(f, dict) and f.get("f"):
                out[key] = str(f["f"])
                break
    return out


def build(dets: dict, picks: list[dict], date: str) -> dict:
    """The sheet from the pages in memory ({symbol: page}) and picks.json rows."""
    price = {p.get("s"): _num(p.get("p")) for p in picks}
    rows = {}
    for s in sorted(dets):
        r = row(dets[s], price.get(s))
        if any(v is not None for v in r):
            rows[s] = r
    return {"v": 1, "date": date, "cols": COLS, "defs": defs(dets), "rows": rows}


def write(dets: dict, picks: list[dict], date: str, path: Path | None = None) -> int:
    """Writes docs/data/ask_sheet.json; returns the number of stocks in it."""
    sheet = build(dets, picks, date)
    p = path or OUT / "ask_sheet.json"
    p.write_text(json.dumps(sheet, separators=(",", ":"), ensure_ascii=False))
    return len(sheet["rows"])


def from_files(base: Path = OUT) -> int:
    picks = json.loads((base / "picks.json").read_text())
    dets = {f.stem: json.loads(f.read_text()) for f in sorted((base / "fin").glob("*.json"))}
    return write(dets, picks.get("picks") or [], str(picks.get("date") or ""), base / "ask_sheet.json")


if __name__ == "__main__":
    print(f"[asksheet] {from_files()} stocks")
