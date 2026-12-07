#!/usr/bin/env python3
"""
US Options Premium Seller Scanner (Cash-Secured Puts & Covered Calls)

Pulls live intraday option chains from Nasdaq for the GARP shortlist (or custom
tickers), computes exact Black-Scholes IV and Delta from live mid prices, filters
for liquid OTM contracts, and ranks highest-premium & highest-annualized-yield
contracts across upcoming expiration dates.
"""

from __future__ import annotations

import argparse
import math
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import requests

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
SHORTLIST_CSV = OUTPUT_DIR / "garp_shortlist.csv"

NASDAQ_URL = "https://api.nasdaq.com/api/quote/{ticker}/option-chain"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}


# --- Black-Scholes helpers (pure stdlib math) ---
def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(s: float, k: float, t: float, r: float, sigma: float, is_call: bool) -> float:
    if t <= 0 or sigma <= 0:
        return max(0.0, s - k) if is_call else max(0.0, k - s)
    sqrt_t = math.sqrt(t)
    d1 = (math.log(s / k) + (r + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    if is_call:
        return s * norm_cdf(d1) - k * math.exp(-r * t) * norm_cdf(d2)
    return k * math.exp(-r * t) * norm_cdf(-d2) - s * norm_cdf(-d1)


def bs_delta(s: float, k: float, t: float, r: float, sigma: float, is_call: bool) -> float:
    if t <= 0 or sigma <= 0:
        if is_call:
            return 1.0 if s > k else 0.0
        return -1.0 if s < k else 0.0
    d1 = (math.log(s / k) + (r + 0.5 * sigma * sigma) * t) / (sigma * math.sqrt(t))
    return norm_cdf(d1) if is_call else norm_cdf(d1) - 1.0


def implied_vol(price: float, s: float, k: float, t: float, r: float, is_call: bool) -> float | None:
    if price <= 0 or s <= 0 or k <= 0 or t <= 0:
        return None
    intrinsic = max(0.0, s - k * math.exp(-r * t)) if is_call else max(0.0, k * math.exp(-r * t) - s)
    if price <= intrinsic + 1e-6:
        return None
    lo, hi = 0.01, 4.0
    if bs_price(s, k, t, r, hi, is_call) < price:
        return hi
    for _ in range(45):
        mid = 0.5 * (lo + hi)
        if bs_price(s, k, t, r, mid, is_call) < price:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def parse_num(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip().replace(",", "").replace("$", "")
    if not s or s in ("--", "N/A", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_spot(last_trade_str: str | None) -> float | None:
    if not last_trade_str:
        return None
    m = re.search(r"\$([0-9,]+\.\d+)", last_trade_str)
    if not m:
        return None
    return float(m.group(1).replace(",", ""))


def fetch_ticker_options(
    ticker: str,
    from_date: date,
    to_date: date,
    risk_free: float = 0.0425,
) -> list[dict[str, Any]]:
    params = {
        "assetclass": "stocks",
        "limit": 500,
        "fromdate": from_date.isoformat(),
        "todate": to_date.isoformat(),
        "money": "at",
        "excode": "oprac",
        "callput": "callput",
    }
    resp = requests.get(NASDAQ_URL.format(ticker=ticker), params=params, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    payload = resp.json()
    data = payload.get("data")
    if not data or not data.get("table") or not data["table"].get("rows"):
        return []

    spot = parse_spot(data.get("lastTrade"))
    if not spot or spot <= 0:
        return []

    today = date.today()
    current_expiry: date | None = None
    contracts: list[dict[str, Any]] = []

    for row in data["table"]["rows"]:
        exp_group = row.get("expirygroup")
        if exp_group:
            try:
                current_expiry = datetime.strptime(exp_group.strip(), "%B %d, %Y").date()
            except ValueError:
                current_expiry = None
            continue

        if current_expiry is None:
            continue

        strike = parse_num(row.get("strike"))
        if strike is None or strike <= 0:
            continue

        dte = (current_expiry - today).days
        if dte < 1:
            continue
        t_years = dte / 365.0

        for side in ("put", "call"):
            prefix = "p_" if side == "put" else "c_"
            is_call = side == "call"
            bid = parse_num(row.get(prefix + "Bid"))
            ask = parse_num(row.get(prefix + "Ask"))
            last = parse_num(row.get(prefix + "Last"))
            vol = parse_num(row.get(prefix + "Volume")) or 0.0
            oi = parse_num(row.get(prefix + "Openinterest")) or 0.0

            if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
                continue

            mid = 0.5 * (bid + ask)
            spread_pct = (ask - bid) / mid if mid > 0 else 1.0

            # OTM check
            if side == "put" and strike > spot * 1.005:
                continue
            if side == "call" and strike < spot * 0.995:
                continue

            iv = implied_vol(mid, spot, strike, t_years, risk_free, is_call)
            if iv is None:
                continue
            delta = bs_delta(spot, strike, t_years, risk_free, iv, is_call)
            abs_delta = abs(delta)

            # Collateral: Cash-secured put uses strike * 100; Covered call uses spot * 100
            collateral = (strike * 100.0) if side == "put" else (spot * 100.0)
            premium_usd = mid * 100.0
            bid_usd = bid * 100.0
            roc = premium_usd / collateral
            ann_yield = roc * (365.0 / dte)

            # Cushion/upside to strike
            otm_pct = ((spot - strike) / spot) if side == "put" else ((strike - spot) / spot)
            breakeven = (strike - mid) if side == "put" else (spot - mid)

            contracts.append(
                {
                    "ticker": ticker,
                    "side": side.upper(),
                    "spot": spot,
                    "expiry": current_expiry.isoformat(),
                    "dte": dte,
                    "strike": strike,
                    "bid": bid,
                    "ask": ask,
                    "mid": mid,
                    "last": last,
                    "spread_pct": spread_pct,
                    "volume": int(vol),
                    "oi": int(oi),
                    "iv": iv,
                    "delta": delta,
                    "abs_delta": abs_delta,
                    "otm_pct": otm_pct,
                    "premium_usd": premium_usd,
                    "bid_usd": bid_usd,
                    "collateral": collateral,
                    "roc": roc,
                    "ann_yield": ann_yield,
                    "breakeven": breakeven,
                }
            )
    return contracts


def format_table(df: pd.DataFrame) -> str:
    if df.empty:
        return "_No matching contracts._"
    out = pd.DataFrame(
        {
            "Ticker": df["ticker"],
            "Type": df["side"],
            "Spot": df["spot"].map(lambda x: f"${x:,.2f}"),
            "Expiry": df["expiry"],
            "DTE": df["dte"],
            "Strike": df["strike"].map(lambda x: f"${x:,.2f}"),
            "Bid/Ask": [f"${b:.2f}/${a:.2f}" for b, a in zip(df["bid"], df["ask"])],
            "Prem/Ctr": df["premium_usd"].map(lambda x: f"${x:,.0f}"),
            "Collat": df["collateral"].map(lambda x: f"${x:,.0f}"),
            "ROC": df["roc"].map(lambda x: f"{x*100:.2f}%"),
            "AnnYld": df["ann_yield"].map(lambda x: f"{x*100:.1f}%"),
            "IV": df["iv"].map(lambda x: f"{x*100:.0f}%"),
            "Delta": df["delta"].map(lambda x: f"{x:+.2f}"),
            "OTM%": df["otm_pct"].map(lambda x: f"{x*100:.1f}%"),
            "OI/Vol": [f"{o}/{v}" for o, v in zip(df["oi"], df["volume"])],
        }
    )
    return out.to_markdown(index=False)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Live US Options Premium Seller Scanner")
    p.add_argument("--tickers", type=str, default=None, help="Comma-separated tickers (defaults to GARP shortlist)")
    p.add_argument("--side", choices=["put", "call", "both"], default="both", help="Option side to scan")
    p.add_argument("--min-dte", type=int, default=3, help="Minimum days to expiration")
    p.add_argument("--max-dte", type=int, default=55, help="Maximum days to expiration")
    p.add_argument("--min-delta", type=float, default=0.18, help="Min absolute delta (OTM filter)")
    p.add_argument("--max-delta", type=float, default=0.40, help="Max absolute delta (OTM filter)")
    p.add_argument("--max-spread", type=float, default=0.20, help="Max bid-ask spread as fraction of mid (0.20 = 20%%)")
    p.add_argument("--min-oi", type=int, default=10, help="Min open interest (or volume >= 5)")
    p.add_argument("--top", type=int, default=15, help="Rows per summary table")
    p.add_argument("--workers", type=int, default=6, help="Concurrent fetch threads")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    if args.tickers:
        tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    elif SHORTLIST_CSV.exists():
        tickers = pd.read_csv(SHORTLIST_CSV)["ticker"].dropna().astype(str).tolist()
    else:
        raise SystemExit("No --tickers provided and output/garp_shortlist.csv not found.")

    today = date.today()
    from_date = today + timedelta(days=max(1, args.min_dte))
    to_date = today + timedelta(days=args.max_dte)

    print(
        f"[info] Scanning live options for {len(tickers)} stocks "
        f"({from_date.isoformat()} to {to_date.isoformat()})..."
    )

    all_rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(fetch_ticker_options, tk, from_date, to_date): tk for tk in tickers}
        for fut in as_completed(futs):
            tk = futs[fut]
            try:
                all_rows.extend(fut.result())
            except Exception as exc:
                print(f"[warn] {tk}: {exc}")

    if not all_rows:
        print("No option contracts fetched.")
        return

    df = pd.DataFrame(all_rows)
    df.to_csv(OUTPUT_DIR / "options_scan_raw.csv", index=False)

    # Apply liquidity and delta filters
    liq = (df["spread_pct"] <= args.max_spread) & ((df["oi"] >= args.min_oi) | (df["volume"] >= 5))
    delta_ok = (df["abs_delta"] >= args.min_delta) & (df["abs_delta"] <= args.max_delta)
    dte_ok = (df["dte"] >= args.min_dte) & (df["dte"] <= args.max_dte)
    side_ok = True if args.side == "both" else (df["side"] == args.side.upper())

    filtered = df[liq & delta_ok & dte_ok & side_ok].copy()
    filtered.to_csv(OUTPUT_DIR / "options_scan.csv", index=False)

    print(f"[result] Total OTM contracts fetched: {len(df)} -> {len(filtered)} liquid contracts in {args.min_delta:.2f}-{args.max_delta:.2f} delta.\n")

    if filtered.empty:
        print("No contracts matched filters. Try widening --min-delta/--max-delta or --max-spread.")
        return

    # View 1: Best annualized yield (one best contract per ticker+side)
    puts = filtered[filtered["side"] == "PUT"]
    calls = filtered[filtered["side"] == "CALL"]

    top_puts_yield = (
        puts.sort_values("ann_yield", ascending=False)
        .drop_duplicates(subset=["ticker"])
        .head(args.top)
    )
    top_calls_yield = (
        calls.sort_values("ann_yield", ascending=False)
        .drop_duplicates(subset=["ticker"])
        .head(args.top)
    )

    # View 2: Highest raw cash premium per 1 contract (best per ticker across puts, 3-55 DTE)
    top_puts_raw = (
        puts.sort_values("premium_usd", ascending=False)
        .drop_duplicates(subset=["ticker"])
        .head(args.top)
    )

    # View 3: Sweet-spot 25-45 DTE monthly income puts (lower gamma / lower event risk)
    monthly_puts = (
        puts[(puts["dte"] >= 25) & (puts["dte"] <= 48)]
        .sort_values("ann_yield", ascending=False)
        .drop_duplicates(subset=["ticker"])
        .head(args.top)
    )

    sections = [
        f"# Live Options Premium Scan ({datetime.now().strftime('%Y-%m-%d %H:%M')})",
        "",
        f"- **Tickers scanned:** {len(tickers)} ({', '.join(tickers)})",
        f"- **Filters:** OTM `{args.min_delta:.2f}–{args.max_delta:.2f}` |Delta|, `{args.min_dte}–{args.max_dte}` DTE, "
        f"Bid-Ask spread `<= {args.max_spread*100:.0f}%`, OI `>= {args.min_oi}` (or Vol `>= 5`)",
        "",
        "## 1. Highest Annualized Yield — Cash-Secured Puts (Best Date per Stock)",
        format_table(top_puts_yield),
        "",
        "## 2. Highest Annualized Yield — Covered Calls (Best Date per Stock)",
        format_table(top_calls_yield),
        "",
        "## 3. Highest Raw Cash Premium ($) per 1 Put Contract (Best Date per Stock)",
        format_table(top_puts_raw),
        "",
        "## 4. Monthly Income Sweet Spot (25–48 DTE Cash-Secured Puts, Best per Stock)",
        format_table(monthly_puts),
        "",
    ]

    report_text = "\n".join(sections)
    print(report_text)

    report_path = OUTPUT_DIR / "options_report.md"
    report_path.write_text(report_text)
    print(f"[saved] {OUTPUT_DIR / 'options_scan.csv'}")
    print(f"[saved] {report_path}")


if __name__ == "__main__":
    main()
