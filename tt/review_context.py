"""tt/review_context.py — Build SOP v0.3 review_context.json for thinktank reviews.

Per SOP-1 (docs/review-upgrade-prescribe-v0.3.md): review-type questions must
inject structured data BEFORE the panel runs, so reviewers prescribe with
numbers instead of hand-waving.

Usage:
    python3 -m tt.review_context TMUS QQQ > /tmp/review-ctx.json
    python3 -m tt.review_context --doc "bear-market-plan" --meta '{"author":"user"}' > /tmp/ctx.json
    python3 thinktank.py ask --context-data /tmp/review-ctx.json ...

Schema (SOP-1 v0.3):
    {
      "schema_version": "1.0",
      "generated_at": "ISO-8601",
      "source": "tt/review_context.py",
      "subjects": [
        {"name": str, "type": "equity|index|macro|doc",
         "price": float|null, "pe_ttm": float|null,
         "key_levels": {"support": [...], "resistance": [...]},
         "recent_events": [{"date": str, "event": str, "source": str}],
         "data_missing": bool,
         "metadata": {...}}
      ],
      "market": {"qqq_vs_200ma_pct": float|null, "vix": float|null},
      "stale_after_hours": 24
    }

Rules:
- Missing numeric data -> null, NEVER 0.0.
- data_missing=true -> panel may not prescribe quantitatively for that subject.
- Non-equity subjects use type=doc with key info in metadata.
"""
import argparse
import datetime
import json
import sys

# Reuse Yahoo fetch + indicator math from stock_context (PR #8, private main).
try:
    from tt.stock_context import fetch_daily, rsi, macd, sma
except ImportError:
    # Fallback when run as standalone script: load sibling module by path.
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from stock_context import fetch_daily, rsi, macd, sma

SCHEMA_VERSION = "1.0"
STALE_HOURS = 24


def build_equity(ticker):
    """Build one subject entry for an equity/index ticker."""
    rows, err = fetch_daily(ticker)
    if err:
        return {"name": ticker, "type": "equity", "price": None,
                "pe_ttm": None,
                "key_levels": {"support": [], "resistance": []},
                "recent_events": [],
                "data_missing": True,
                "metadata": {"fetch_error": err}}
    closes = [r["close"] for r in rows]
    last = rows[-1]
    ma10, ma20 = sma(closes, 10), sma(closes, 20)
    ma50, ma200 = sma(closes, 50), sma(closes, 200)
    hi52 = round(max(r["high"] for r in rows[-252:]), 2) if len(rows) >= 60 else None
    lo52 = round(min(r["low"] for r in rows[-252:]), 2) if len(rows) >= 60 else None

    support, resistance = [], []
    for ma in (ma10, ma20, ma50, ma200):
        if ma is None:
            continue
        (support if ma < last["close"] else resistance).append(ma)
    if lo52:
        support.append(lo52)
    if hi52:
        resistance.append(hi52)

    rsi14 = rsi(closes)
    m_line, m_sig, m_hist = macd(closes)
    return {
        "name": ticker,
        "type": "equity",
        "price": round(last["close"], 2),
        "pe_ttm": None,  # fundamentals need manual lookup per SOP-1
        "key_levels": {"support": sorted(support), "resistance": sorted(resistance)},
        "recent_events": [],
        "data_missing": False,
        "metadata": {
            "rsi_14": rsi14,
            "macd_histogram": m_hist,
            "ma_10": ma10, "ma_20": ma20, "ma_50": ma50, "ma_200": ma200,
            "high_52w": hi52, "low_52w": lo52,
            "day_change_pct": round((last["close"] / rows[-2]["close"] - 1) * 100, 2)
            if len(rows) > 1 else None,
        },
    }


def build_market():
    """Market-wide context: QQQ vs 200MA, VIX (VIX via ^VIX ticker)."""
    rows, err = fetch_daily("QQQ")
    qqq_vs_200ma = None
    if not err:
        closes = [r["close"] for r in rows]
        ma200 = sma(closes, 200)
        if ma200:
            qqq_vs_200ma = round((closes[-1] / ma200 - 1) * 100, 1)
    vix = None
    vrows, verr = fetch_daily("^VIX")
    if not verr and vrows:
        vix = round(vrows[-1]["close"], 1)
    return {"qqq_vs_200ma_pct": qqq_vs_200ma, "vix": vix}


def build_doc(name, meta):
    """Non-equity subject: document, proposal, or macro topic."""
    try:
        metadata = json.loads(meta) if meta else {}
    except ValueError:
        metadata = {"note": meta}
    return {"name": name, "type": "doc", "price": None, "pe_ttm": None,
            "key_levels": {"support": [], "resistance": []},
            "recent_events": [], "data_missing": False, "metadata": metadata}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tickers", nargs="*", help="Equity tickers, e.g. TMUS QQQ")
    ap.add_argument("--doc", default=None, help="Non-equity subject name")
    ap.add_argument("--meta", default=None, help="JSON metadata for --doc")
    ap.add_argument("--no-market", action="store_true",
                    help="Skip market-wide QQQ/VIX fetch")
    ap.add_argument("-o", "--output", default=None)
    a = ap.parse_args()

    subjects = [build_equity(t.upper()) for t in a.tickers]
    if a.doc:
        subjects.append(build_doc(a.doc, a.meta))

    ctx = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "source": "tt/review_context.py",
        "subjects": subjects,
        "market": {} if a.no_market else build_market(),
        "stale_after_hours": STALE_HOURS,
    }
    out = json.dumps(ctx, ensure_ascii=False, indent=1)
    if a.output:
        open(a.output, "w").write(out)
        print("wrote %s" % a.output, file=sys.stderr)
    else:
        print(out)


if __name__ == "__main__":
    main()
