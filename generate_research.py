#!/usr/bin/env python3
"""
Dynamically generates output/deep_dive_research.md from the latest live
GARP shortlist, credit spreads, options scan, and fresh ticker news headlines.
Run automatically on every local refresh and GitHub Actions scan so the
Research tab is never stale.
"""

from __future__ import annotations

import html
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"


def clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    s = html.unescape(raw)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def fetch_ticker_headlines(ticker: str, company: str, max_items: int = 2) -> list[tuple[str, str]]:
    """Fetch fresh Google News finance headlines for a ticker (returns [(title, url)])."""
    short_name = company.split(",")[0].split(" Inc")[0].split(" Corp")[0].strip()
    query = urllib.parse.quote(f"{ticker} {short_name} stock earnings when:7d")
    url = f"https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 StockResearchBot/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            root = ET.fromstring(resp.read())
        out: list[tuple[str, str]] = []
        for item in root.findall(".//item")[:max_items]:
            title = clean_text(item.findtext("title"))
            link = clean_text(item.findtext("link"))
            if title:
                out.append((title, link))
        return out
    except Exception:
        return []


def fmt_pct(val: Any, signed: bool = False) -> str:
    if val is None or pd.isna(val):
        return "-"
    v = float(val) * 100.0
    return f"{v:+.1f}%" if signed else f"{v:.1f}%"


def fmt_usd(val: Any, dec: int = 2) -> str:
    if val is None or pd.isna(val):
        return "-"
    return f"${float(val):,.{dec}f}"


def main() -> None:
    shortlist_path = OUTPUT_DIR / "garp_shortlist.csv"
    all_path = OUTPUT_DIR / "sp500_all.csv"
    spreads_path = OUTPUT_DIR / "credit_spreads.csv"
    options_path = OUTPUT_DIR / "options_scan.csv"

    if not shortlist_path.exists():
        raise SystemExit("garp_shortlist.csv not found. Run screener.py first.")

    stocks = pd.read_csv(shortlist_path)
    universe_n = len(pd.read_csv(all_path)) if all_path.exists() else 503
    spreads = pd.read_csv(spreads_path) if spreads_path.exists() else pd.DataFrame()
    options = pd.read_csv(options_path) if options_path.exists() else pd.DataFrame()

    now_str = datetime.now().strftime("%B %d, %Y (%I:%M %p)")

    uptrend = stocks[stocks["pct_above_200dma"].fillna(-1) >= 0].copy()
    pullback = stocks[stocks["pct_above_200dma"].fillna(1) < 0].copy()
    avg_pe = stocks["forward_pe"].mean()
    avg_roic = stocks["roic"].mean()
    avg_rev = stocks["rev_growth_ttm"].mean()

    # Select 6 diverse live spotlights: top 3 overall + top 3 uptrend leaders (deduped)
    spotlight_rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for df_src, label in ((uptrend.head(3), "Uptrend Leader"), (stocks.head(5), "Top GARP Score")):
        for row in df_src.to_dict(orient="records"):
            tk = row["ticker"]
            if tk in seen:
                continue
            seen.add(tk)
            row["_bucket"] = label if (row.get("pct_above_200dma") or -1) >= 0 else "Pullback GARP"
            spotlight_rows.append(row)
            if len(spotlight_rows) >= 6:
                break
        if len(spotlight_rows) >= 6:
            break

    # Fetch fresh 7-day headlines for spotlight tickers in parallel
    news_by_ticker: dict[str, list[tuple[str, str]]] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {
            pool.submit(fetch_ticker_headlines, r["ticker"], str(r.get("name", ""))): r["ticker"]
            for r in spotlight_rows
        }
        for fut in as_completed(futs):
            tk = futs[fut]
            try:
                news_by_ticker[tk] = fut.result()
            except Exception:
                news_by_ticker[tk] = []

    lines: list[str] = [
        "# Live S&P 500 GARP & Options Research Brief",
        "",
        f"**Auto-Generated:** {now_str}  ",
        f"**Universe:** {universe_n} S&P 500 stocks → **{len(stocks)} passing GARP/Quality filters** | "
        f"**{len(spreads)} liquid credit spreads** | **{len(options)} single-leg options**  ",
        "**Note:** Auto-updated on every scheduled scan. For research/educational use only, not financial advice.",
        "",
        "---",
        "",
        "## 1. Live Market Regime & Shortlist Snapshot",
        f"- **Trend Split:** **{len(uptrend)} stocks above 200DMA** (constructive uptrend) vs. **{len(pullback)} stocks below 200DMA** (pullback/reset setups).",
        f"- **Shortlist Averages:** Forward P/E `{avg_pe:.1f}x`, YoY Revenue Growth `{avg_rev*100:.1f}%`, ROIC `{avg_roic*100:.1f}%`.",
        f"- **Top Uptrend Names:** " + (", ".join(f"`{t}`" for t in uptrend["ticker"].head(6).tolist()) or "None"),
        f"- **Deepest Quality Pullbacks:** "
        + (", ".join(f"`{t}` ({fmt_pct(p, True)})" for t, p in zip(pullback.sort_values("pct_above_200dma")["ticker"].head(5), pullback.sort_values("pct_above_200dma")["pct_above_200dma"].head(5))) or "None"),
        "",
        "---",
        "",
        "## 2. Live Upcoming Earnings Calendar (Nearest First)",
    ]

    if "days_to_earnings" in stocks.columns:
        earn_df = stocks[stocks["next_earnings"].notna()].sort_values("days_to_earnings").head(10)
        if not earn_df.empty:
            for _, r in earn_df.iterrows():
                d_left = int(r["days_to_earnings"])
                warn = " ⚠️ **IMMINENT**" if d_left <= 14 else ""
                lines.append(
                    f"- **`{r['ticker']}`** ({r['name']}) — **`{r['next_earnings']}`** ({d_left} days away){warn}"
                )
        else:
            lines.append("- No upcoming earnings dates reported yet.")
    else:
        lines.append("- Earnings date data unavailable.")

    lines.extend(["", "---", "", "## 3. Top 6 Live GARP Spotlights & Best Spread Setups", ""])

    for idx, r in enumerate(spotlight_rows, start=1):
        tk = r["ticker"]
        earn_str = (
            f"{r['next_earnings']} ({int(r['days_to_earnings'])}d)"
            if pd.notna(r.get("next_earnings")) and pd.notna(r.get("days_to_earnings"))
            else "N/A"
        )
        lines.append(f"### {idx}) {r['name']} (`{tk}`) — {r['_bucket']} (Score {r['garp_score']:.1f})")
        lines.append(
            f"- **Valuation & Growth:** Price `{fmt_usd(r['price'])}` | Mkt Cap `${r['market_cap_b']:.0f}B` | "
            f"Fwd P/E `{r['forward_pe']:.1f}x` | Eff. PEG `{r['effective_peg']:.2f}` | "
            f"Rev Growth `{fmt_pct(r['rev_growth_ttm'])}` | Fwd EPS `{fmt_pct(r['eff_eps_growth'])}`"
        )
        lines.append(
            f"- **Quality & Trend:** Op Margin `{fmt_pct(r['op_margin'])}` | ROIC `{fmt_pct(r['roic'])}` | "
            f"FCF Yield `{fmt_pct(r['fcf_yield'])}` | vs 200DMA `{fmt_pct(r['pct_above_200dma'], True)}` | "
            f"1Y Target `{fmt_pct(r['analyst_upside'], True)}` | **Next Earnings:** `{earn_str}`"
        )

        # Best live monthly Bull Put Credit Spread for this ticker (prefer no-earnings)
        if not spreads.empty:
            tk_spr = spreads[(spreads["ticker"] == tk) & (spreads["spread_type"] == "BULL_PUT")]
            no_earn_spr = tk_spr[~tk_spr["earnings_before_expiry"].fillna(False)]
            pool_spr = no_earn_spr if not no_earn_spr.empty else tk_spr
            monthly_spr = pool_spr[(pool_spr["dte"] >= 20) & (pool_spr["dte"] <= 48)]
            chosen_df = monthly_spr if not monthly_spr.empty else pool_spr
            if not chosen_df.empty:
                best = chosen_df.sort_values("ror", ascending=False).iloc[0]
                warn_e = " ⚠️ *(crosses earnings)*" if bool(best.get("earnings_before_expiry")) else " *(before earnings)*"
                lines.append(
                    f"- **Best Live Bull Put Spread:** Exp `{best['expiry']}` ({int(best['dte'])} DTE) · "
                    f"Sell `${best['short_strike']:g}P` / Buy `${best['long_strike']:g}P` (`${best['width']:g}w`) → "
                    f"**${best['credit_usd']:.0f} credit** / **${best['max_risk']:.0f} max risk** "
                    f"(**{best['ror']*100:.1f}% RoR**, {best['pop']*100:.0f}% POP, OI {int(best['short_oi'])}){warn_e}"
                )

        # Best live Cash-Secured Put
        if not options.empty:
            tk_opt = options[(options["ticker"] == tk) & (options["side"] == "PUT") & (options["dte"] >= 20)]
            if not tk_opt.empty:
                best_p = tk_opt.sort_values("ann_yield", ascending=False).iloc[0]
                lines.append(
                    f"- **Top Monthly Put:** Exp `{best_p['expiry']}` `${best_p['strike']:g}P` → "
                    f"**${best_p['premium_usd']:.0f}** cash on `${best_p['collateral']:,.0f}` collateral "
                    f"({best_p['roc']*100:.1f}% ROC / {best_p['ann_yield']*100:.0f}% ann., {best_p['delta']:+.2f}Δ)"
                )

        # Fresh 7-day headlines
        headlines = news_by_ticker.get(tk, [])
        if headlines:
            for h_title, _ in headlines:
                lines.append(f"- **Recent News:** {h_title}")
        lines.append("")

    # Sector Diversification summary
    non_tech = stocks[~stocks["sector"].str.contains("Tech", case=False, na=False)].head(6)
    if not non_tech.empty:
        lines.extend(["---", "", "## 4. Non-Tech Diversification Picks Passing Today"])
        for _, r in non_tech.iterrows():
            lines.append(
                f"- **`{r['ticker']}`** ({r['name']} — {r['sector']}): Fwd P/E `{r['forward_pe']:.1f}x`, "
                f"ROIC `{fmt_pct(r['roic'])}`, FCF Yield `{fmt_pct(r['fcf_yield'])}`, "
                f"200DMA `{fmt_pct(r['pct_above_200dma'], True)}`, Next Earn `{r.get('next_earnings') or 'N/A'}`"
            )
        lines.append("")

    out_path = OUTPUT_DIR / "deep_dive_research.md"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[saved] {out_path} ({len(lines)} lines, {len(spotlight_rows)} live spotlights)")


if __name__ == "__main__":
    main()
