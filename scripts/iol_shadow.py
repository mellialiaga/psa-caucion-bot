"""Read-only diagnostic: offline IOL order book versus BYMA dashboard snapshot."""
import argparse
from datetime import datetime
import json
from math import isfinite
from pathlib import Path


def timestamp(value):
    value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise ValueError("timezone required")
    return value


def shadow(byma, iol, term):
    allowed = (1, 7, 30)
    if term not in allowed or iol["currency"] != "ARS":
        raise ValueError("unsupported term or currency")
    kpis = byma["kpis"]
    if kpis["source"] != "BYMA":
        raise ValueError("unexpected dashboard source")
    actual = kpis.get("observed_terms", {}).get(f"{term}D", term)
    book = iol["quotes"]
    if book["error"] is not None or book["meta"]["status_code"] != 200:
        raise ValueError("IOL error")
    fetched_at = timestamp(book["meta"]["timestamp"])
    rate = kpis.get(f"last_{term}d")
    byma_at = kpis.get("as_of", {}).get(f"{term}D")
    if byma_at:
        byma_at = timestamp(byma_at)
    levels = [row for row in book["data"] if row["position"] == 1]
    if len(levels) > 1:
        raise ValueError("ambiguous book")
    def side(name):
        entry = levels[0].get(name) if levels else None
        val = entry.get("rate") if entry else None
        size = entry.get("amount") if entry else None
        if not all(type(x) in (int, float) and isfinite(x) and x > 0 for x in (val, size)):
            return None
        return val
    return {
        "currency": "ARS",
        "requested_days": term,
        "byma_observed_days": actual,
        "duration_matches": actual == term,
        "byma_reported_tna": rate if type(rate) in (int, float) and isfinite(rate) else None,
        "byma_as_of": byma_at.isoformat() if byma_at else None,
        "byma_quality": byma["quality"] if byma["quality"] in ("ok", "partial", "no_data", "error") else "unknown",
        "iol_book_bid_tna": side("bid"),
        "iol_book_ask_tna": side("ask"),
        "iol_response_at": fetched_at.isoformat(),
        "timestamps_gap_seconds": abs((fetched_at - byma_at).total_seconds()) if byma_at else None,
        "eligible_as_fallback": False,
        "note": "Order book vs BYMA observed rate; IOL response timestamp is not quote freshness.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--byma", type=Path, required=True)
    parser.add_argument("--iol", type=Path, required=True)
    parser.add_argument("--term", type=int, required=True, choices=(1, 7, 30))
    args = parser.parse_args()
    try:
        byma, iol = [json.loads(p.read_text(encoding="utf-8")) for p in (args.byma, args.iol)]
        if iol["term_days"] != args.term:
            raise ValueError("IOL term mismatch")
        print(json.dumps(shadow(byma, iol, args.term), allow_nan=False, indent=2))
    except (KeyError, TypeError, ValueError, AttributeError, OSError, OverflowError):
        parser.exit(2, "Invalid snapshot or unsupported comparison; raw inputs omitted.\n")


if __name__ == "__main__":
    main()
