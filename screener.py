#!/usr/bin/env python3
"""
S&P 500 Quality Growth / GARP Stock Screener

Fetches live fundamental, valuation, quality (ROIC/ROE/margins/FCF), forward
consensus estimate, and trend metrics for all S&P 500 constituents in a single
batch query, caches locally, filters by GARP rules, and ranks on a 0-100 score.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "cache"
OUTPUT_DIR = BASE_DIR / "output"

TV_SCAN_URL = "https://scanner.tradingview.com/america/scan"

TV_COLUMNS = [
    "name",
    "description",
    "sector",
    "industry",
    "close",
    "market_cap_basic",
    "price_earnings_ttm",
    "price_earnings_growth_ttm",
    "enterprise_value_ebitda_ttm",
    "price_free_cash_flow_ttm",
    "price_sales_ratio",
    "earnings_per_share_forecast_next_fy",
    "revenue_forecast_next_fy",
    "total_revenue_ttm",
    "total_revenue_yoy_growth_ttm",
    "total_revenue_yoy_growth_fy",
    "earnings_per_share_diluted_yoy_growth_ttm",
    "earnings_per_share_diluted_yoy_growth_fy",
    "operating_margin_ttm",
    "net_margin_ttm",
    "gross_margin_ttm",
    "ebitda_margin_ttm",
    "free_cash_flow_ttm",
    "free_cash_flow_margin_ttm",
    "return_on_invested_capital",
    "return_on_equity",
    "return_on_assets",
    "debt_to_equity",
    "current_ratio",
    "SMA50",
    "SMA200",
    "price_52_week_high",
    "price_52_week_low",
    "Perf.Y",
    "Perf.6M",
    "Perf.3M",
    "beta_1_year",
    "dividend_yield_recent",
    "price_target_1y",
    "average_volume_30d_calc",
    "earnings_release_next_date",
    "earnings_release_next_trading_date_fq",
]


def safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def pct_to_dec(val: Any) -> float | None:
    f = safe_float(val)
    return (f / 100.0) if f is not None else None


def fetch_sp500_snapshot(cache_ttl_hours: float = 6.0, refresh: bool = False) -> pd.DataFrame:
    """Fetch S&P 500 fundamentals & technicals with local CSV caching."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / "sp500_snapshot.csv"
    meta_file = CACHE_DIR / "sp500_snapshot_meta.json"

    if not refresh and cache_file.exists():
        age_hours = (time.time() - cache_file.stat().st_mtime) / 3600.0
        if age_hours < cache_ttl_hours:
            print(f"[info] Loading cached S&P 500 snapshot ({age_hours:.1f}h old)...")
            return pd.read_csv(cache_file)

    print("[info] Fetching live S&P 500 snapshot...")
    payload = {
        "symbols": {"symbolset": ["SYML:SP;SPX"]},
        "columns": TV_COLUMNS,
        "range": [0, 600],
    }
    resp = requests.post(
        TV_SCAN_URL,
        json=payload,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) StockScreener/1.0"},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()

    rows: list[dict[str, Any]] = []
    for item in data.get("data", []):
        raw = dict(zip(TV_COLUMNS, item.get("d", [])))
        price = safe_float(raw.get("close"))
        mkt_cap = safe_float(raw.get("market_cap_basic"))
        trailing_pe = safe_float(raw.get("price_earnings_ttm"))
        fwd_eps = safe_float(raw.get("earnings_per_share_forecast_next_fy"))
        fwd_rev = safe_float(raw.get("revenue_forecast_next_fy"))
        ttm_rev = safe_float(raw.get("total_revenue_ttm"))
        fcf_ttm = safe_float(raw.get("free_cash_flow_ttm"))
        sma50 = safe_float(raw.get("SMA50"))
        sma200 = safe_float(raw.get("SMA200"))
        high52 = safe_float(raw.get("price_52_week_high"))
        target_1y = safe_float(raw.get("price_target_1y"))

        forward_pe = (price / fwd_eps) if (price and fwd_eps and fwd_eps > 0) else None
        ttm_eps = (price / trailing_pe) if (price and trailing_pe and trailing_pe > 0) else None
        fwd_eps_growth = ((fwd_eps / ttm_eps) - 1.0) if (fwd_eps and ttm_eps and ttm_eps > 0.25) else None
        fwd_rev_growth = ((fwd_rev / ttm_rev) - 1.0) if (fwd_rev and ttm_rev and ttm_rev > 0) else None

        rev_growth_ttm = pct_to_dec(raw.get("total_revenue_yoy_growth_ttm"))
        eps_growth_ttm = pct_to_dec(raw.get("earnings_per_share_diluted_yoy_growth_ttm"))

        # Sustainable growth basis: blend TTM revenue growth, forward revenue growth, and forward EPS growth
        rev_candidates = [g for g in (rev_growth_ttm, fwd_rev_growth) if g is not None]
        sust_rev_growth = sum(rev_candidates) / len(rev_candidates) if rev_candidates else None

        eps_candidates = [g for g in (fwd_eps_growth, eps_growth_ttm) if g is not None]
        # Prefer forward EPS growth if available, else TTM EPS growth
        eff_eps_growth = fwd_eps_growth if fwd_eps_growth is not None else eps_growth_ttm

        # Effective PEG: forward P/E divided by sustainable blended growth (capped at 45% to avoid spike distortion)
        effective_peg: float | None = None
        if forward_pe is not None and forward_pe > 0:
            growth_parts = []
            if sust_rev_growth is not None and sust_rev_growth > 0:
                growth_parts.append(min(sust_rev_growth, 0.45))
            if eff_eps_growth is not None and eff_eps_growth > 0:
                growth_parts.append(min(eff_eps_growth, 0.45))
            if growth_parts:
                blended_g = sum(growth_parts) / len(growth_parts)
                if blended_g >= 0.03:
                    effective_peg = forward_pe / (blended_g * 100.0)

        fcf_yield = (fcf_ttm / mkt_cap) if (fcf_ttm is not None and mkt_cap and mkt_cap > 0) else None
        pct_above_200dma = ((price - sma200) / sma200) if (price and sma200 and sma200 > 0) else None
        pct_from_52w_high = ((price - high52) / high52) if (price and high52 and high52 > 0) else None
        ma50_vs_200 = ((sma50 - sma200) / sma200) if (sma50 and sma200 and sma200 > 0) else None
        analyst_upside = ((target_1y - price) / price) if (price and target_1y and price > 0) else None

        # Next earnings date (Unix timestamp -> YYYY-MM-DD)
        today_utc = date.today()
        next_earn_date: str | None = None
        days_to_earnings: int | None = None
        for ts_key in ("earnings_release_next_date", "earnings_release_next_trading_date_fq"):
            ts_val = safe_float(raw.get(ts_key))
            if ts_val and ts_val > 0:
                cand = datetime.fromtimestamp(ts_val, timezone.utc).date()
                if cand >= today_utc:
                    next_earn_date = cand.isoformat()
                    days_to_earnings = (cand - today_utc).days
                    break

        rows.append(
            {
                "ticker": str(raw.get("name", "")).strip(),
                "name": str(raw.get("description", "")).strip(),
                "sector": str(raw.get("sector", "")).strip(),
                "industry": str(raw.get("industry", "")).strip(),
                "price": price,
                "market_cap_b": (mkt_cap / 1e9) if mkt_cap else None,
                "forward_pe": forward_pe,
                "trailing_pe": trailing_pe,
                "tv_peg": safe_float(raw.get("price_earnings_growth_ttm")),
                "effective_peg": effective_peg,
                "ev_ebitda": safe_float(raw.get("enterprise_value_ebitda_ttm")),
                "price_fcf": safe_float(raw.get("price_free_cash_flow_ttm")),
                "price_sales": safe_float(raw.get("price_sales_ratio")),
                "rev_growth_ttm": rev_growth_ttm,
                "fwd_rev_growth": fwd_rev_growth,
                "sust_rev_growth": sust_rev_growth,
                "eps_growth_ttm": eps_growth_ttm,
                "fwd_eps_growth": fwd_eps_growth,
                "eff_eps_growth": eff_eps_growth,
                "op_margin": pct_to_dec(raw.get("operating_margin_ttm")),
                "net_margin": pct_to_dec(raw.get("net_margin_ttm")),
                "gross_margin": pct_to_dec(raw.get("gross_margin_ttm")),
                "fcf_margin": pct_to_dec(raw.get("free_cash_flow_margin_ttm")),
                "fcf_b": (fcf_ttm / 1e9) if fcf_ttm is not None else None,
                "fcf_yield": fcf_yield,
                "roic": pct_to_dec(raw.get("return_on_invested_capital")),
                "roe": pct_to_dec(raw.get("return_on_equity")),
                "roa": pct_to_dec(raw.get("return_on_assets")),
                "debt_to_equity": safe_float(raw.get("debt_to_equity")),
                "current_ratio": safe_float(raw.get("current_ratio")),
                "pct_above_200dma": pct_above_200dma,
                "pct_from_52w_high": pct_from_52w_high,
                "ma50_vs_200": ma50_vs_200,
                "perf_1y": pct_to_dec(raw.get("Perf.Y")),
                "perf_6m": pct_to_dec(raw.get("Perf.6M")),
                "perf_3m": pct_to_dec(raw.get("Perf.3M")),
                "beta": safe_float(raw.get("beta_1_year")),
                "div_yield": pct_to_dec(raw.get("dividend_yield_recent")),
                "target_1y": target_1y,
                "analyst_upside": analyst_upside,
                "next_earnings": next_earn_date,
                "days_to_earnings": days_to_earnings,
            }
        )

    df = pd.DataFrame(rows).drop_duplicates(subset=["ticker"]).sort_values("ticker").reset_index(drop=True)
    df.to_csv(cache_file, index=False)
    meta_file.write_text(
        json.dumps(
            {
                "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
                "count": len(df),
            },
            indent=2,
        )
    )
    return df


def pct_rank(series: pd.Series, ascending: bool = True) -> pd.Series:
    """Return 0-100 percentile rank; NaNs receive neutral 50."""
    return (series.rank(pct=True, ascending=ascending) * 100.0).fillna(50.0)


def screen_and_score(df: pd.DataFrame, args: argparse.Namespace) -> pd.DataFrame:
    """Apply Quality Growth / GARP filters and compute composite score (0-100)."""
    work = df.copy()

    if args.sector:
        work = work[work["sector"].str.contains(args.sector, case=False, na=False)]

    # Drop dual-class duplicates (keep primary liquid class if both GOOG/GOOGL exist only when requested)
    if args.dedupe_classes:
        work = work[~work["ticker"].isin(["GOOG", "FOX", "NWSA"])]

    is_financial = work["sector"].isin(["Finance"])

    cond_price = work["price"].notna() & work["forward_pe"].notna()
    cond_pe = (work["forward_pe"] >= args.min_pe) & (work["forward_pe"] <= args.max_pe)
    cond_peg = work["effective_peg"].notna() & (work["effective_peg"] > 0) & (work["effective_peg"] <= args.max_peg)
    cond_rev = work["rev_growth_ttm"].notna() & (work["rev_growth_ttm"] >= args.min_rev_growth)
    cond_fwd_rev = work["fwd_rev_growth"].isna() | (work["fwd_rev_growth"] >= args.min_fwd_rev_growth)
    cond_eps = work["eff_eps_growth"].notna() & (work["eff_eps_growth"] >= args.min_eps_growth)
    cond_opm = work["op_margin"].notna() & (work["op_margin"] >= args.min_op_margin)
    cond_roic = is_financial | (work["roic"].notna() & (work["roic"] >= args.min_roic))
    cond_roe = work["roe"].notna() & (work["roe"] >= args.min_roe)
    cond_fcf = is_financial | (work["fcf_b"].notna() & (work["fcf_b"] > 0))
    cond_de = is_financial | work["debt_to_equity"].isna() | (work["debt_to_equity"] <= args.max_debt_to_equity)

    filtered = work[
        cond_price
        & cond_pe
        & cond_peg
        & cond_rev
        & cond_fwd_rev
        & cond_eps
        & cond_opm
        & cond_roic
        & cond_roe
        & cond_fcf
        & cond_de
    ].copy()

    if filtered.empty:
        return filtered

    # Clip outliers before percentile ranking so anomalies don't skew scores
    rev_c = filtered["sust_rev_growth"].clip(0.0, 0.45)
    eps_c = filtered["eff_eps_growth"].clip(0.0, 0.50)
    opm_c = filtered["op_margin"].clip(0.0, 0.60)
    roic_c = filtered["roic"].fillna(filtered["roe"]).clip(0.0, 0.60)
    fcf_m_c = filtered["fcf_margin"].clip(0.0, 0.50)
    pe_c = filtered["forward_pe"].clip(8.0, 45.0)
    peg_c = filtered["effective_peg"].clip(0.4, 3.0)
    fcf_y_c = filtered["fcf_yield"].clip(0.0, 0.10)

    # Pillar 1: Growth (30%)
    filtered["growth_score"] = 0.55 * pct_rank(rev_c, True) + 0.45 * pct_rank(eps_c, True)

    # Pillar 2: Quality (30%)
    filtered["quality_score"] = (
        0.40 * pct_rank(roic_c, True)
        + 0.35 * pct_rank(opm_c, True)
        + 0.25 * pct_rank(fcf_m_c, True)
    )

    # Pillar 3: Valuation / GARP (25%)
    filtered["valuation_score"] = (
        0.40 * pct_rank(peg_c, False)
        + 0.35 * pct_rank(pe_c, False)
        + 0.25 * pct_rank(fcf_y_c, True)
    )

    # Pillar 4: Trend & Analyst Sanity (15%)
    # Reward constructive uptrends (near or modestly above 200DMA) + analyst target upside
    def trend_curve(pct_200: float | None) -> float:
        if pct_200 is None or pd.isna(pct_200):
            return 50.0
        # Peak around +5% to +20% above 200DMA; penalize deep downtrends or extreme blowoffs
        if pct_200 < -0.25:
            return 10.0
        if pct_200 <= 0.15:
            return 50.0 + (pct_200 / 0.15) * 45.0
        if pct_200 <= 0.40:
            return 95.0 - ((pct_200 - 0.15) / 0.25) * 25.0
        return 65.0

    trend_base = filtered["pct_above_200dma"].apply(trend_curve)
    upside_rank = pct_rank(filtered["analyst_upside"].clip(-0.15, 0.45), True)
    filtered["trend_score"] = 0.55 * trend_base + 0.45 * upside_rank

    filtered["garp_score"] = (
        0.30 * filtered["growth_score"]
        + 0.30 * filtered["quality_score"]
        + 0.25 * filtered["valuation_score"]
        + 0.15 * filtered["trend_score"]
    )

    return filtered.sort_values("garp_score", ascending=False).reset_index(drop=True)


def format_display_table(df: pd.DataFrame, top_n: int) -> pd.DataFrame:
    sub = df.head(top_n).copy()
    return pd.DataFrame(
        {
            "Rank": range(1, len(sub) + 1),
            "Ticker": sub["ticker"],
            "Company": sub["name"].str.slice(0, 24),
            "Sector": sub["sector"].str.slice(0, 18),
            "Price": sub["price"].map(lambda x: f"${x:,.2f}" if pd.notna(x) else "-"),
            "MktCap": sub["market_cap_b"].map(lambda x: f"${x:,.0f}B" if pd.notna(x) else "-"),
            "FwdPE": sub["forward_pe"].map(lambda x: f"{x:.1f}x" if pd.notna(x) else "-"),
            "PEG": sub["effective_peg"].map(lambda x: f"{x:.2f}" if pd.notna(x) else "-"),
            "RevGr": sub["rev_growth_ttm"].map(lambda x: f"{x*100:.1f}%" if pd.notna(x) else "-"),
            "FwdEPS": sub["eff_eps_growth"].map(lambda x: f"{x*100:.1f}%" if pd.notna(x) else "-"),
            "OpMgn": sub["op_margin"].map(lambda x: f"{x*100:.1f}%" if pd.notna(x) else "-"),
            "ROIC": sub["roic"].map(lambda x: f"{x*100:.1f}%" if pd.notna(x) else "-"),
            "FCFYld": sub["fcf_yield"].map(lambda x: f"{x*100:.1f}%" if pd.notna(x) else "-"),
            "vs200D": sub["pct_above_200dma"].map(lambda x: f"{x*100:+.1f}%" if pd.notna(x) else "-"),
            "Upside": sub["analyst_upside"].map(lambda x: f"{x*100:+.1f}%" if pd.notna(x) else "-"),
            "NextEarn": [
                f"{d} ({int(n)}d)" if (pd.notna(d) and pd.notna(n)) else "-"
                for d, n in zip(sub.get("next_earnings", [None] * len(sub)), sub.get("days_to_earnings", [None] * len(sub)))
            ],
            "Score": sub["garp_score"].map(lambda x: f"{x:.1f}"),
        }
    )


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="S&P 500 Quality Growth / GARP Screener")
    p.add_argument("--top", type=int, default=20, help="Number of top ranked stocks to display")
    p.add_argument("--sector", type=str, default=None, help="Filter by sector substring (e.g. Technology)")
    p.add_argument("--min-pe", type=float, default=8.0, help="Minimum Forward P/E")
    p.add_argument("--max-pe", type=float, default=35.0, help="Maximum Forward P/E")
    p.add_argument("--max-peg", type=float, default=2.2, help="Maximum effective PEG ratio")
    p.add_argument("--min-rev-growth", type=float, default=0.08, help="Min TTM revenue growth (0.08 = 8%%)")
    p.add_argument("--min-fwd-rev-growth", type=float, default=0.06, help="Min forward revenue growth (0.06 = 6%%)")
    p.add_argument("--min-eps-growth", type=float, default=0.08, help="Min forward/effective EPS growth (0.08 = 8%%)")
    p.add_argument("--min-op-margin", type=float, default=0.15, help="Min operating margin (0.15 = 15%%)")
    p.add_argument("--min-roic", type=float, default=0.12, help="Min ROIC for non-financials (0.12 = 12%%)")
    p.add_argument("--min-roe", type=float, default=0.15, help="Min ROE (0.15 = 15%%)")
    p.add_argument("--max-debt-to-equity", type=float, default=2.0, help="Max Debt/Equity ratio for non-financials")
    p.add_argument("--no-dedupe-classes", dest="dedupe_classes", action="store_false", help="Keep dual share classes")
    p.add_argument("--refresh", action="store_true", help="Ignore local cache and re-fetch live data")
    p.set_defaults(dedupe_classes=True)
    return p.parse_args()


def main() -> None:
    args = parse_args()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    snapshot = fetch_sp500_snapshot(refresh=args.refresh)
    snapshot.to_csv(OUTPUT_DIR / "sp500_all.csv", index=False)

    shortlist = screen_and_score(snapshot, args)
    shortlist.to_csv(OUTPUT_DIR / "garp_shortlist.csv", index=False)

    print(
        f"\n[result] Screened {len(snapshot)} S&P 500 stocks -> {len(shortlist)} passed Quality Growth / GARP filters.\n"
    )
    if shortlist.empty:
        print("No stocks passed the current filters. Try loosening --max-pe, --max-peg, or --min-rev-growth.")
        return

    display_df = format_display_table(shortlist, args.top)
    table_md = display_df.to_markdown(index=False)
    print(table_md)

    report_path = OUTPUT_DIR / "shortlist_report.md"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    report_lines = [
        f"# S&P 500 Quality Growth / GARP Shortlist ({now_str})",
        "",
        f"- **Universe screened**: {len(snapshot)} S&P 500 stocks",
        f"- **Passed filters**: {len(shortlist)} stocks",
        f"- **Hard Filters**: Fwd P/E `{args.min_pe}–{args.max_pe}x`, Effective PEG `<= {args.max_peg}`, "
        f"TTM Rev Growth `>= {args.min_rev_growth*100:.0f}%`, Fwd Rev Growth `>= {args.min_fwd_rev_growth*100:.0f}%`, "
        f"EPS Growth `>= {args.min_eps_growth*100:.0f}%`, Op Margin `>= {args.min_op_margin*100:.0f}%`, "
        f"ROIC `>= {args.min_roic*100:.0f}%` (non-financials), ROE `>= {args.min_roe*100:.0f}%`, "
        f"Positive FCF & D/E `<= {args.max_debt_to_equity:.1f}x`",
        "",
        table_md,
        "",
    ]
    report_path.write_text("\n".join(report_lines))
    print(f"\n[saved] Full universe: {OUTPUT_DIR / 'sp500_all.csv'}")
    print(f"[saved] Ranked shortlist: {OUTPUT_DIR / 'garp_shortlist.csv'}")
    print(f"[saved] Markdown report: {report_path}")


if __name__ == "__main__":
    main()
