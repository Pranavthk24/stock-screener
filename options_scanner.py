#!/usr/bin/env python3
"""
US Options Premium & Defined-Risk Credit Spread Scanner

Pulls live intraday option chains from Nasdaq for the GARP shortlist (or custom
tickers), computes exact Black-Scholes IV and Delta from live mid prices, joins
next earnings dates (flagging contracts crossing earnings), filters for liquid
OTM single-leg options AND builds Bull Put / Bear Call Credit Spreads.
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
ALL_STOCKS_CSV = OUTPUT_DIR / "sp500_all.csv"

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


def load_earnings_map() -> dict[str, tuple[str | None, int | None]]:
    """Load next_earnings (YYYY-MM-DD) and days_to_earnings per ticker from screener CSVs."""
    mapping: dict[str, tuple[str | None, int | None]] = {}
    today = date.today()
    for csv_path in (ALL_STOCKS_CSV, SHORTLIST_CSV):
        if not csv_path.exists():
            continue
        df = pd.read_csv(csv_path)
        if "ticker" not in df.columns or "next_earnings" not in df.columns:
            continue
        for _, r in df.iterrows():
            tk = str(r["ticker"]).strip().upper()
            raw_e = r.get("next_earnings")
            if pd.isna(raw_e) or not str(raw_e).strip():
                continue
            e_str = str(raw_e).strip()
            try:
                e_dt = date.fromisoformat(e_str)
                dte_e = (e_dt - today).days
                mapping[tk] = (e_str, dte_e)
            except ValueError:
                pass
    return mapping


def fetch_ticker_options(
    ticker: str,
    from_date: date,
    to_date: date,
    earnings_info: tuple[str | None, int | None],
    risk_free: float = 0.0425,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (otm_single_contracts, all_otm_quotes_for_wings)."""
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
        return [], []

    spot = parse_spot(data.get("lastTrade"))
    if not spot or spot <= 0:
        return [], []

    today = date.today()
    next_earn_str, days_to_earn = earnings_info
    next_earn_date = date.fromisoformat(next_earn_str) if next_earn_str else None

    current_expiry: date | None = None
    contracts: list[dict[str, Any]] = []
    wing_quotes: list[dict[str, Any]] = []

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
        earn_before_exp = bool(next_earn_date and today <= next_earn_date <= current_expiry)

        for side in ("put", "call"):
            prefix = "p_" if side == "put" else "c_"
            is_call = side == "call"
            bid = parse_num(row.get(prefix + "Bid"))
            ask = parse_num(row.get(prefix + "Ask"))
            last = parse_num(row.get(prefix + "Last"))
            vol = parse_num(row.get(prefix + "Volume")) or 0.0
            oi = parse_num(row.get(prefix + "Openinterest")) or 0.0

            # OTM check
            if side == "put" and strike > spot * 1.005:
                continue
            if side == "call" and strike < spot * 0.995:
                continue

            # Save wing quote for long leg pairing (only requires valid ask > 0)
            if ask is not None and ask > 0:
                bid_clean = bid if (bid is not None and bid >= 0 and bid <= ask) else 0.0
                mid_wing = 0.5 * (bid_clean + ask) if bid_clean > 0 else ask
                wing_quotes.append(
                    {
                        "ticker": ticker,
                        "side": side.upper(),
                        "expiry": current_expiry.isoformat(),
                        "strike": strike,
                        "bid": bid_clean,
                        "ask": ask,
                        "mid": mid_wing,
                        "oi": int(oi),
                        "volume": int(vol),
                    }
                )

            if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
                continue

            mid = 0.5 * (bid + ask)
            spread_pct = (ask - bid) / mid if mid > 0 else 1.0

            iv = implied_vol(mid, spot, strike, t_years, risk_free, is_call)
            if iv is None:
                continue
            delta = bs_delta(spot, strike, t_years, risk_free, iv, is_call)
            abs_delta = abs(delta)

            collateral = (strike * 100.0) if side == "put" else (spot * 100.0)
            premium_usd = mid * 100.0
            bid_usd = bid * 100.0
            roc = premium_usd / collateral
            ann_yield = roc * (365.0 / dte)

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
                    "next_earnings": next_earn_str,
                    "days_to_earnings": days_to_earn,
                    "earnings_before_expiry": earn_before_exp,
                }
            )
    return contracts, wing_quotes


def build_credit_spreads(
    short_df: pd.DataFrame,
    wings_df: pd.DataFrame,
    max_width_pct: float = 0.10,
    max_widths_per_short: int = 2,
) -> pd.DataFrame:
    """Pair liquid short OTM legs with further-OTM protective long legs on the same expiry."""
    if short_df.empty or wings_df.empty:
        return pd.DataFrame()

    # Index wing quotes by (ticker, expiry, side) for fast lookup
    wing_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in wings_df.to_dict(orient="records"):
        key = (row["ticker"], row["expiry"], row["side"])
        wing_groups.setdefault(key, []).append(row)

    spreads: list[dict[str, Any]] = []

    for s in short_df.to_dict(orient="records"):
        key = (s["ticker"], s["expiry"], s["side"])
        candidates = wing_groups.get(key, [])
        if not candidates:
            continue

        spot = s["spot"]
        short_k = s["strike"]
        is_put = s["side"] == "PUT"

        # Practical target width bounds ($1 up to max($25, 10% of spot))
        max_w = max(25.0, min(50.0, spot * max_width_pct))
        min_w = 1.0 if spot < 120 else 2.5

        paired_for_short: list[dict[str, Any]] = []
        for lng in candidates:
            long_k = lng["strike"]
            width = (short_k - long_k) if is_put else (long_k - short_k)
            if width < min_w or width > max_w:
                continue

            net_credit = s["mid"] - lng["mid"]
            nat_credit = s["bid"] - lng["ask"]  # conservative immediate-fill credit
            if net_credit < 0.20 or nat_credit <= 0:
                continue

            credit_to_width = net_credit / width
            # Keep balanced credit spreads (12%–55% of width; avoids penny traps & ITM-like distortions)
            if credit_to_width < 0.12 or credit_to_width > 0.55:
                continue

            credit_usd = net_credit * 100.0
            max_risk = (width - net_credit) * 100.0
            if max_risk < 50.0:
                continue

            ror = credit_usd / max_risk
            ann_ror = ror * (365.0 / s["dte"])
            breakeven = (short_k - net_credit) if is_put else (short_k + net_credit)
            pop = max(0.0, min(0.99, 1.0 - s["abs_delta"]))

            paired_for_short.append(
                {
                    "ticker": s["ticker"],
                    "spread_type": "BULL_PUT" if is_put else "BEAR_CALL",
                    "side": s["side"],
                    "spot": spot,
                    "expiry": s["expiry"],
                    "dte": s["dte"],
                    "short_strike": short_k,
                    "long_strike": long_k,
                    "width": width,
                    "short_mid": s["mid"],
                    "long_mid": lng["mid"],
                    "net_credit": net_credit,
                    "nat_credit": nat_credit,
                    "credit_usd": credit_usd,
                    "max_risk": max_risk,
                    "credit_pct_width": credit_to_width,
                    "ror": ror,
                    "ann_ror": ann_ror,
                    "pop": pop,
                    "breakeven": breakeven,
                    "otm_pct": s["otm_pct"],
                    "short_iv": s["iv"],
                    "short_delta": s["delta"],
                    "abs_delta": s["abs_delta"],
                    "short_oi": s["oi"],
                    "short_vol": s["volume"],
                    "long_oi": lng["oi"],
                    "next_earnings": s["next_earnings"],
                    "days_to_earnings": s["days_to_earnings"],
                    "earnings_before_expiry": s["earnings_before_expiry"],
                }
            )

        # Keep the top N widths per short strike (prefer narrowest high-RoR spreads)
        paired_for_short.sort(key=lambda x: (-x["ror"], x["max_risk"]))
        spreads.extend(paired_for_short[:max_widths_per_short])

    if not spreads:
        return pd.DataFrame()
    return pd.DataFrame(spreads).sort_values("ann_ror", ascending=False).reset_index(drop=True)


def fmt_earn_cell(earn_date: Any, before_exp: Any) -> str:
    if pd.isna(earn_date) or not str(earn_date).strip():
        return "-"
    flag = " ⚠️" if bool(before_exp) else ""
    return f"{earn_date}{flag}"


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
            "NextEarn": [fmt_earn_cell(e, f) for e, f in zip(df["next_earnings"], df["earnings_before_expiry"])],
            "OI/Vol": [f"{o}/{v}" for o, v in zip(df["oi"], df["volume"])],
        }
    )
    return out.to_markdown(index=False)


def format_spreads_table(df: pd.DataFrame) -> str:
    if df.empty:
        return "_No matching credit spreads._"
    out = pd.DataFrame(
        {
            "Ticker": df["ticker"],
            "Strategy": df["spread_type"],
            "Spot": df["spot"].map(lambda x: f"${x:,.2f}"),
            "Expiry": df["expiry"],
            "DTE": df["dte"],
            "Legs (Short/Long)": [
                f"${s:g}/${l:g} (${w:g}w)" for s, l, w in zip(df["short_strike"], df["long_strike"], df["width"])
            ],
            "Credit": df["credit_usd"].map(lambda x: f"${x:,.0f}"),
            "MaxRisk": df["max_risk"].map(lambda x: f"${x:,.0f}"),
            "RoR": df["ror"].map(lambda x: f"{x*100:.1f}%"),
            "AnnRoR": df["ann_ror"].map(lambda x: f"{x*100:.0f}%"),
            "POP": df["pop"].map(lambda x: f"{x*100:.0f}%"),
            "Delta": df["short_delta"].map(lambda x: f"{x:+.2f}"),
            "NextEarn": [fmt_earn_cell(e, f) for e, f in zip(df["next_earnings"], df["earnings_before_expiry"])],
            "ShortOI": df["short_oi"],
        }
    )
    return out.to_markdown(index=False)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Live US Options & Defined-Risk Credit Spread Scanner")
    p.add_argument("--tickers", type=str, default=None, help="Comma-separated tickers (defaults to GARP shortlist)")
    p.add_argument("--side", choices=["put", "call", "both"], default="both", help="Option side to scan")
    p.add_argument("--min-dte", type=int, default=3, help="Minimum days to expiration")
    p.add_argument("--max-dte", type=int, default=55, help="Maximum days to expiration")
    p.add_argument("--min-delta", type=float, default=0.12, help="Min absolute delta (OTM filter)")
    p.add_argument("--max-delta", type=float, default=0.42, help="Max absolute delta (OTM filter)")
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

    earnings_map = load_earnings_map()
    today = date.today()
    from_date = today + timedelta(days=max(1, args.min_dte))
    to_date = today + timedelta(days=args.max_dte)

    print(
        f"[info] Scanning live options & credit spreads for {len(tickers)} stocks "
        f"({from_date.isoformat()} to {to_date.isoformat()})..."
    )

    all_rows: list[dict[str, Any]] = []
    all_wings: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {
            pool.submit(fetch_ticker_options, tk, from_date, to_date, earnings_map.get(tk, (None, None))): tk
            for tk in tickers
        }
        for fut in as_completed(futs):
            tk = futs[fut]
            try:
                rows, wings = fut.result()
                all_rows.extend(rows)
                all_wings.extend(wings)
            except Exception as exc:
                print(f"[warn] {tk}: {exc}")

    if not all_rows:
        print("No option contracts fetched.")
        return

    df = pd.DataFrame(all_rows)
    wings_df = pd.DataFrame(all_wings)
    df.to_csv(OUTPUT_DIR / "options_scan_raw.csv", index=False)

    liq = (df["spread_pct"] <= args.max_spread) & ((df["oi"] >= args.min_oi) | (df["volume"] >= 5))
    delta_ok = (df["abs_delta"] >= args.min_delta) & (df["abs_delta"] <= args.max_delta)
    dte_ok = (df["dte"] >= args.min_dte) & (df["dte"] <= args.max_dte)
    side_ok = True if args.side == "both" else (df["side"] == args.side.upper())

    filtered = df[liq & delta_ok & dte_ok & side_ok].copy()
    filtered.to_csv(OUTPUT_DIR / "options_scan.csv", index=False)

    # Build defined-risk credit spreads using liquid short legs (<= 0.38 delta)
    short_for_spreads = filtered[filtered["abs_delta"] <= 0.38].copy()
    spreads_df = build_credit_spreads(short_for_spreads, wings_df)
    spreads_df.to_csv(OUTPUT_DIR / "credit_spreads.csv", index=False)

    print(
        f"[result] Single-leg OTM: {len(df)} fetched -> {len(filtered)} liquid | "
        f"Credit spreads built: {len(spreads_df)}\n"
    )

    if filtered.empty:
        print("No contracts matched filters.")
        return

    puts = filtered[filtered["side"] == "PUT"]
    calls = filtered[filtered["side"] == "CALL"]

    top_puts_yield = puts.sort_values("ann_yield", ascending=False).drop_duplicates(subset=["ticker"]).head(args.top)
    top_calls_yield = calls.sort_values("ann_yield", ascending=False).drop_duplicates(subset=["ticker"]).head(args.top)
    monthly_puts = (
        puts[(puts["dte"] >= 25) & (puts["dte"] <= 48)]
        .sort_values("ann_yield", ascending=False)
        .drop_duplicates(subset=["ticker"])
        .head(args.top)
    )

    bull_puts = (
        spreads_df[spreads_df["spread_type"] == "BULL_PUT"]
        .sort_values("ror", ascending=False)
        .drop_duplicates(subset=["ticker"])
        .head(args.top)
        if not spreads_df.empty
        else pd.DataFrame()
    )
    monthly_bull_puts = (
        spreads_df[(spreads_df["spread_type"] == "BULL_PUT") & (spreads_df["dte"] >= 25) & (spreads_df["dte"] <= 48)]
        .sort_values("ror", ascending=False)
        .drop_duplicates(subset=["ticker"])
        .head(args.top)
        if not spreads_df.empty
        else pd.DataFrame()
    )
    bear_calls = (
        spreads_df[spreads_df["spread_type"] == "BEAR_CALL"]
        .sort_values("ror", ascending=False)
        .drop_duplicates(subset=["ticker"])
        .head(args.top)
        if not spreads_df.empty
        else pd.DataFrame()
    )

    sections = [
        f"# Live Options & Credit Spreads Scan ({datetime.now().strftime('%Y-%m-%d %H:%M')})",
        "",
        f"- **Tickers scanned:** {len(tickers)} ({', '.join(tickers)})",
        f"- **Filters:** OTM `{args.min_delta:.2f}–{args.max_delta:.2f}` |Delta|, `{args.min_dte}–{args.max_dte}` DTE, "
        f"Bid-Ask spread `<= {args.max_spread*100:.0f}%`, OI `>= {args.min_oi}` (or Vol `>= 5`)",
        "- **`⚠️` in NextEarn:** Earnings date falls **on or before** contract expiration (elevated gap risk).",
        "",
        "## 1. Top Defined-Risk Bull Put Credit Spreads (Best RoR per Stock)",
        format_spreads_table(bull_puts),
        "",
        "## 2. Monthly Bull Put Credit Spreads (25–48 DTE, Best per Stock)",
        format_spreads_table(monthly_bull_puts),
        "",
        "## 3. Top Bear Call Credit Spreads (Best RoR per Stock)",
        format_spreads_table(bear_calls),
        "",
        "## 4. Highest Annualized Yield — Cash-Secured Puts (Best Date per Stock)",
        format_table(top_puts_yield),
        "",
        "## 5. Highest Annualized Yield — Covered Calls (Best Date per Stock)",
        format_table(top_calls_yield),
        "",
        "## 6. Monthly Income Sweet Spot (25–48 DTE Cash-Secured Puts)",
        format_table(monthly_puts),
        "",
    ]

    report_text = "\n".join(sections)
    print(report_text)

    report_path = OUTPUT_DIR / "options_report.md"
    report_path.write_text(report_text)
    print(f"[saved] {OUTPUT_DIR / 'options_scan.csv'}")
    print(f"[saved] {OUTPUT_DIR / 'credit_spreads.csv'}")
    print(f"[saved] {report_path}")


if __name__ == "__main__":
    main()
