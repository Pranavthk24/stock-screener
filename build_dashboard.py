#!/usr/bin/env python3
"""
Builds a mobile-first, interactive static web dashboard in docs/
from the latest GARP screener, live options & credit spreads scan, and research report.

Outputs:
  docs/index.html  - Responsive mobile web app (works on GitHub Pages, Cloudflare Pages, or locally)
  docs/data.json   - Structured JSON payload for fast client-side filtering & sorting
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
DOCS_DIR = BASE_DIR / "docs"


def clean_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    records = df.to_dict(orient="records")
    cleaned: list[dict[str, Any]] = []
    for row in records:
        item: dict[str, Any] = {}
        for k, v in row.items():
            if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                item[k] = None
            elif pd.isna(v):
                item[k] = None
            else:
                item[k] = v
        cleaned.append(item)
    return cleaned


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <meta name="theme-color" content="#0b1120" />
  <title>US GARP, Options &amp; Credit Spreads</title>
  <style>
    :root {
      --bg: #0b1120;
      --surface: #111827;
      --surface2: #1e293b;
      --border: #273449;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --green: #10b981;
      --green-bg: rgba(16, 185, 129, 0.14);
      --red: #f43f5e;
      --red-bg: rgba(244, 63, 94, 0.14);
      --amber: #f59e0b;
      --amber-bg: rgba(245, 158, 11, 0.14);
      --blue: #38bdf8;
      --blue-bg: rgba(56, 189, 248, 0.14);
      --radius: 14px;
    }
    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
      padding-bottom: 84px;
    }
    header {
      position: sticky;
      top: 0;
      z-index: 20;
      background: rgba(11, 17, 32, 0.92);
      backdrop-filter: blur(12px);
      border-bottom: 1px solid var(--border);
      padding: 12px 16px 10px;
    }
    .hdr-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      max-width: 1100px;
      margin: 0 auto;
    }
    h1 {
      margin: 0;
      font-size: 1.05rem;
      font-weight: 700;
      letter-spacing: -0.01em;
    }
    .hdr-actions {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
      justify-content: flex-end;
    }
    .hdr-btn {
      font-size: 0.74rem;
      font-weight: 700;
      color: var(--text);
      background: var(--surface2);
      border: 1px solid var(--border);
      padding: 5px 9px;
      border-radius: 999px;
      cursor: pointer;
      text-decoration: none;
      white-space: nowrap;
    }
    .hdr-btn:active { opacity: 0.75; }
    .hdr-btn-accent {
      background: var(--blue-bg);
      color: var(--blue);
      border-color: rgba(56, 189, 248, 0.45);
    }
    .stamp {
      font-size: 0.72rem;
      color: var(--muted);
      background: var(--surface2);
      padding: 3px 9px;
      border-radius: 999px;
      white-space: nowrap;
    }
    main {
      max-width: 1100px;
      margin: 0 auto;
      padding: 14px 14px 20px;
    }
    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 10px;
      margin-bottom: 14px;
    }
    @media (min-width: 680px) {
      .kpi-grid { grid-template-columns: repeat(4, 1fr); }
    }
    .kpi {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 12px;
    }
    .kpi-label { font-size: 0.72rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
    .kpi-val { font-size: 1.25rem; font-weight: 700; margin-top: 3px; }
    .kpi-sub { font-size: 0.75rem; color: var(--muted); margin-top: 2px; }

    .controls {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 12px;
      margin-bottom: 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .ctrl-row {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }
    input[type="search"], select {
      background: var(--surface2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 8px 10px;
      font-size: 0.86rem;
      outline: none;
      flex: 1;
      min-width: 120px;
    }
    .chips {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .chip {
      border: 1px solid var(--border);
      background: var(--surface2);
      color: var(--muted);
      border-radius: 999px;
      padding: 6px 11px;
      font-size: 0.77rem;
      font-weight: 600;
      cursor: pointer;
    }
    .chip.active {
      background: var(--blue-bg);
      color: var(--blue);
      border-color: var(--blue);
    }
    .chip.active-green {
      background: var(--green-bg);
      color: var(--green);
      border-color: var(--green);
    }

    .card-list {
      display: grid;
      grid-template-columns: 1fr;
      gap: 10px;
    }
    @media (min-width: 760px) {
      .card-list { grid-template-columns: repeat(2, 1fr); }
    }
    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 13px;
    }
    .card-hdr {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 10px;
      margin-bottom: 6px;
    }
    .ticker-badge {
      display: inline-flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
      font-size: 1.03rem;
      font-weight: 800;
    }
    .sub-txt { font-size: 0.78rem; color: var(--muted); }
    .earn-row { margin-top: 5px; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    .pill {
      display: inline-block;
      padding: 3px 8px;
      border-radius: 999px;
      font-size: 0.72rem;
      font-weight: 700;
    }
    .pill-green { background: var(--green-bg); color: var(--green); }
    .pill-red { background: var(--red-bg); color: var(--red); }
    .pill-amber { background: var(--amber-bg); color: var(--amber); }
    .pill-blue { background: var(--blue-bg); color: var(--blue); }
    .pill-muted { background: var(--surface2); color: var(--muted); }

    .metrics {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 8px;
      margin-top: 8px;
      padding-top: 8px;
      border-top: 1px solid var(--border);
    }
    .m-item { display: flex; flex-direction: column; }
    .m-lbl { font-size: 0.67rem; color: var(--muted); text-transform: uppercase; }
    .m-val { font-size: 0.87rem; font-weight: 650; }
    .pos { color: var(--green); }
    .neg { color: var(--red); }
    .warn { color: var(--amber); }

    .research-box {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px;
      font-size: 0.9rem;
    }
    .research-box h2, .research-box h3 { color: var(--blue); margin-top: 18px; margin-bottom: 6px; }
    .research-box h1 { font-size: 1.2rem; margin-bottom: 10px; }
    .research-box ul { padding-left: 18px; }
    .research-box li { margin-bottom: 6px; }
    .research-box code { background: var(--surface2); padding: 1px 5px; border-radius: 5px; font-size: 0.82rem; }

    .notice {
      background: var(--amber-bg);
      border: 1px solid rgba(245, 158, 11, 0.35);
      color: #fde68a;
      border-radius: 12px;
      padding: 10px 12px;
      font-size: 0.79rem;
      margin-bottom: 12px;
    }

    .bottom-nav {
      position: fixed;
      bottom: 0;
      left: 0;
      right: 0;
      z-index: 30;
      background: rgba(15, 23, 42, 0.96);
      backdrop-filter: blur(12px);
      border-top: 1px solid var(--border);
      display: flex;
      justify-content: space-around;
      padding: 8px 4px calc(8px + env(safe-area-inset-bottom));
    }
    .nav-btn {
      flex: 1;
      max-width: 140px;
      background: none;
      border: none;
      color: var(--muted);
      font-size: 0.78rem;
      font-weight: 700;
      padding: 8px 4px;
      border-radius: 10px;
      cursor: pointer;
    }
    .nav-btn.active {
      color: var(--blue);
      background: var(--blue-bg);
    }
    .hidden { display: none !important; }
    .empty { text-align: center; padding: 36px 16px; color: var(--muted); }
  </style>
</head>
<body>
  <header>
    <div class="hdr-top">
      <div>
        <h1>US GARP &amp; Options</h1>
        <div class="stamp" id="updated-stamp" style="display:inline-block;margin-top:4px">Loading...</div>
      </div>
      <div class="hdr-actions">
        <button class="hdr-btn" id="btn-refresh" type="button">↻ Refresh</button>
        <a class="hdr-btn hdr-btn-accent" href="https://github.com/Pranavthk24/stock-screener/actions/workflows/update-dashboard.yml" target="_blank" rel="noopener">⚡ Run Scan</a>
      </div>
    </div>
  </header>

  <main>
    <!-- TAB 1: CREDIT SPREADS -->
    <section id="tab-spreads">
      <div class="kpi-grid" id="spr-kpis"></div>
      <div class="notice">
        <strong>Defined-Risk Credit Spreads:</strong> Sell an OTM option and buy a further-OTM wing on the same expiry to cap max loss &amp; slash collateral. Tap <strong>No Earnings</strong> to hide spreads crossing an earnings date.
      </div>
      <div class="controls">
        <div class="ctrl-row">
          <input type="search" id="spr-search" placeholder="Filter ticker (e.g. AVGO, LRCX, NTAP)..." />
          <select id="spr-sort">
            <option value="ann_ror">Sort: Ann. Return on Risk</option>
            <option value="ror">Sort: Return on Risk (%)</option>
            <option value="credit_usd">Sort: Net Credit ($)</option>
            <option value="pop">Sort: Prob. of Profit</option>
            <option value="max_risk_asc">Sort: Lowest Max Risk</option>
            <option value="short_oi">Sort: Short Leg OI</option>
          </select>
        </div>
        <div class="chips" id="spr-type-chips">
          <button class="chip active" data-val="BULL_PUT">Bull Put Spreads</button>
          <button class="chip" data-val="BEAR_CALL">Bear Call Spreads</button>
          <button class="chip" data-val="ALL">Both</button>
        </div>
        <div class="chips" id="spr-dte-chips">
          <button class="chip active" data-val="ALL">All Dates</button>
          <button class="chip" data-val="WEEKLY">Weekly (≤14 DTE)</button>
          <button class="chip" data-val="MONTHLY">Monthly (25–48 DTE)</button>
        </div>
        <div class="chips" id="spr-risk-chips">
          <button class="chip active" data-val="9999999">Any Max Risk</button>
          <button class="chip" data-val="500">≤ $500</button>
          <button class="chip" data-val="1000">≤ $1,000</button>
          <button class="chip" data-val="2000">≤ $2,000</button>
        </div>
        <div class="chips" id="spr-extra-chips">
          <button class="chip active" data-val="ALL">All OTM (0.12–0.38Δ)</button>
          <button class="chip" data-val="SAFE">Safer (0.12–0.25Δ)</button>
          <button class="chip" data-val="BAL">Balanced (0.25–0.35Δ)</button>
          <button class="chip" data-toggle="sprNoEarn">No Earnings</button>
          <button class="chip active" data-toggle="sprOnePerTicker">Best 1 / Stock</button>
        </div>
      </div>
      <div class="card-list" id="spr-list"></div>
    </section>

    <!-- TAB 2: SINGLE-LEG OPTIONS -->
    <section id="tab-options" class="hidden">
      <div class="kpi-grid" id="opt-kpis"></div>
      <div class="notice">
        <strong>Single-Leg Options:</strong> Cash-Secured Puts &amp; Covered Calls. Watch for red <strong>⚠️ Earnings Before Exp</strong> badges or tap <strong>No Earnings</strong> to filter them out.
      </div>
      <div class="controls">
        <div class="ctrl-row">
          <input type="search" id="opt-search" placeholder="Filter ticker (e.g. AVGO, NTAP, LRCX)..." />
          <select id="opt-sort">
            <option value="ann_yield">Sort: Annualized Yield</option>
            <option value="premium_usd">Sort: Cash Premium ($)</option>
            <option value="roc">Sort: Return on Capital (%)</option>
            <option value="iv">Sort: Implied Volatility</option>
            <option value="oi">Sort: Open Interest</option>
          </select>
        </div>
        <div class="chips" id="opt-side-chips">
          <button class="chip active" data-val="PUT">Cash-Secured Puts</button>
          <button class="chip" data-val="CALL">Covered Calls</button>
          <button class="chip" data-val="ALL">Both</button>
        </div>
        <div class="chips" id="opt-dte-chips">
          <button class="chip active" data-val="ALL">All Dates</button>
          <button class="chip" data-val="WEEKLY">Weekly (≤14 DTE)</button>
          <button class="chip" data-val="MONTHLY">Monthly (25–48 DTE)</button>
        </div>
        <div class="chips" id="opt-collat-chips">
          <button class="chip active" data-val="9999999">Any Collateral</button>
          <button class="chip" data-val="15000">≤ $15K</button>
          <button class="chip" data-val="25000">≤ $25K</button>
          <button class="chip" data-val="40000">≤ $40K</button>
        </div>
        <div class="chips" id="opt-delta-chips">
          <button class="chip active" data-val="ALL">All OTM (0.12–0.42Δ)</button>
          <button class="chip" data-val="SAFE">Safer (0.12–0.25Δ)</button>
          <button class="chip" data-val="BAL">Balanced (0.25–0.35Δ)</button>
          <button class="chip" data-toggle="optNoEarn">No Earnings</button>
          <button class="chip active" data-toggle="optOnePerTicker">Best 1 / Stock</button>
        </div>
      </div>
      <div class="card-list" id="opt-list"></div>
    </section>

    <!-- TAB 3: GARP STOCKS -->
    <section id="tab-stocks" class="hidden">
      <div class="kpi-grid" id="stk-kpis"></div>
      <div class="controls">
        <div class="ctrl-row">
          <input type="search" id="stk-search" placeholder="Search ticker, company, sector..." />
          <select id="stk-sort">
            <option value="garp_score">Sort: GARP Score</option>
            <option value="days_to_earnings_asc">Sort: Nearest Earnings</option>
            <option value="forward_pe_asc">Sort: Lowest Fwd P/E</option>
            <option value="effective_peg_asc">Sort: Lowest PEG</option>
            <option value="roic">Sort: Highest ROIC</option>
            <option value="fcf_yield">Sort: Highest FCF Yield</option>
            <option value="rev_growth_ttm">Sort: Revenue Growth</option>
          </select>
        </div>
        <div class="chips" id="stk-trend-chips">
          <button class="chip active" data-val="ALL">All Passing</button>
          <button class="chip" data-val="UP">Above 200DMA (Uptrend)</button>
          <button class="chip" data-val="PULLBACK">Below 200DMA (Pullback)</button>
        </div>
      </div>
      <div class="card-list" id="stk-list"></div>
    </section>

    <!-- TAB 4: RESEARCH -->
    <section id="tab-research" class="hidden">
      <div class="research-box" id="research-content"></div>
    </section>
  </main>

  <nav class="bottom-nav">
    <button class="nav-btn active" data-tab="spreads">Spreads</button>
    <button class="nav-btn" data-tab="options">Options</button>
    <button class="nav-btn" data-tab="stocks">GARP</button>
    <button class="nav-btn" data-tab="research">Research</button>
  </nav>

  <script>
    window.__INLINE_DATA__ = __INLINE_DATA_PLACEHOLDER__;

    const fmtUsd = (n, dec = 2) => n == null ? "-" : "$" + Number(n).toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
    const fmtStrike = (n) => n == null ? "-" : "$" + Number(n).toLocaleString("en-US", { maximumFractionDigits: 2 });
    const fmtPct = (n, dec = 1, signed = false) => {
      if (n == null) return "-";
      const v = Number(n) * 100;
      return (signed && v > 0 ? "+" : "") + v.toFixed(dec) + "%";
    };

    function earningsBadgeHtml(nextEarn, daysToEarn, beforeExpiry) {
      if (!nextEarn) return `<span class="pill pill-muted">Earn: N/A</span>`;
      const dTxt = daysToEarn != null ? ` (${Math.round(daysToEarn)}d)` : "";
      if (beforeExpiry) {
        return `<span class="pill pill-red">⚠️ Earn ${nextEarn}${dTxt} — BEFORE EXP</span>`;
      }
      if (daysToEarn != null && daysToEarn <= 14) {
        return `<span class="pill pill-amber">⚠️ Earn ${nextEarn}${dTxt}</span>`;
      }
      return `<span class="pill pill-muted">Earn ${nextEarn}${dTxt}</span>`;
    }

    let DATA = window.__INLINE_DATA__;
    const state = {
      sprType: "BULL_PUT",
      sprDte: "ALL",
      sprMaxRisk: 9999999,
      sprDelta: "ALL",
      sprNoEarn: false,
      sprOnePerTicker: true,

      optSide: "PUT",
      optDte: "ALL",
      optCollat: 9999999,
      optDelta: "ALL",
      optNoEarn: false,
      optOnePerTicker: true,

      stkTrend: "ALL",
    };

    function simpleMarkdown(md) {
      if (!md) return "<p>No research report found.</p>";
      let html = md
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/^### (.*)$/gm, "<h3>$1</h3>")
        .replace(/^## (.*)$/gm, "<h2>$1</h2>")
        .replace(/^# (.*)$/gm, "<h1>$1</h1>")
        .replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>")
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        .replace(/^---$/gm, "<hr style='border:none;border-top:1px solid var(--border);margin:14px 0'/>");
      const lines = html.split("\n");
      const out = [];
      let inUl = false;
      for (const line of lines) {
        if (line.trim().startsWith("- ")) {
          if (!inUl) { out.push("<ul>"); inUl = true; }
          out.push("<li>" + line.trim().slice(2) + "</li>");
        } else {
          if (inUl) { out.push("</ul>"); inUl = false; }
          if (line.trim().startsWith("|") || line.trim().startsWith("<h") || line.trim().startsWith("<hr")) {
            if (!line.trim().startsWith("|")) out.push(line);
          } else if (line.trim()) {
            out.push("<p>" + line + "</p>");
          }
        }
      }
      if (inUl) out.push("</ul>");
      return out.join("\n");
    }

    function renderSpreads() {
      const q = document.getElementById("spr-search").value.trim().toUpperCase();
      const sortBy = document.getElementById("spr-sort").value;
      let rows = (DATA.spreads || []).slice();

      if (q) rows = rows.filter(r => r.ticker.includes(q));
      if (state.sprType !== "ALL") rows = rows.filter(r => r.spread_type === state.sprType);
      if (state.sprDte === "WEEKLY") rows = rows.filter(r => r.dte <= 14);
      if (state.sprDte === "MONTHLY") rows = rows.filter(r => r.dte >= 25 && r.dte <= 48);
      rows = rows.filter(r => (r.max_risk || 0) <= state.sprMaxRisk);
      if (state.sprDelta === "SAFE") rows = rows.filter(r => r.abs_delta >= 0.12 && r.abs_delta <= 0.25);
      if (state.sprDelta === "BAL") rows = rows.filter(r => r.abs_delta >= 0.25 && r.abs_delta <= 0.35);
      if (state.sprNoEarn) rows = rows.filter(r => !r.earnings_before_expiry);

      rows.sort((a, b) => {
        if (sortBy === "max_risk_asc") return (a.max_risk || 999999) - (b.max_risk || 999999);
        return (b[sortBy] || 0) - (a[sortBy] || 0);
      });

      if (state.sprOnePerTicker) {
        const seen = new Set();
        rows = rows.filter(r => {
          const key = r.ticker + ":" + r.spread_type;
          if (seen.has(key)) return false;
          seen.add(key);
          return true;
        });
      }

      const topRor = rows.slice().sort((a, b) => (b.ror || 0) - (a.ror || 0))[0];
      const topAnn = rows[0];
      const avgRisk = rows.length ? rows.reduce((s, r) => s + (r.max_risk || 0), 0) / rows.length : 0;
      document.getElementById("spr-kpis").innerHTML = `
        <div class="kpi"><div class="kpi-label">Spreads Shown</div><div class="kpi-val">${rows.length}</div><div class="kpi-sub">from ${(DATA.spreads || []).length} liquid</div></div>
        <div class="kpi"><div class="kpi-label">Top RoR / Trade</div><div class="kpi-val pos">${topRor ? fmtPct(topRor.ror, 1) : "-"}</div><div class="kpi-sub">${topRor ? topRor.ticker + " " + topRor.expiry : "-"}</div></div>
        <div class="kpi"><div class="kpi-label">Top Ann. RoR</div><div class="kpi-val">${topAnn ? fmtPct(topAnn.ann_ror, 0) : "-"}</div><div class="kpi-sub">${topAnn ? topAnn.ticker + " " + fmtUsd(topAnn.credit_usd, 0) : "-"}</div></div>
        <div class="kpi"><div class="kpi-label">Avg Max Risk</div><div class="kpi-val">${rows.length ? fmtUsd(avgRisk, 0) : "-"}</div><div class="kpi-sub">defined collateral</div></div>
      `;

      const list = document.getElementById("spr-list");
      if (!rows.length) {
        list.innerHTML = `<div class="empty">No credit spreads match your current filters. Try raising Max Risk or changing dates.</div>`;
        return;
      }

      list.innerHTML = rows.slice(0, 40).map(r => {
        const isBull = r.spread_type === "BULL_PUT";
        const typeCls = isBull ? "pill-green" : "pill-amber";
        const sideChar = isBull ? "P" : "C";
        const label = isBull ? "BULL PUT" : "BEAR CALL";
        return `
          <div class="card">
            <div class="card-hdr">
              <div>
                <div class="ticker-badge">
                  <span>${r.ticker}</span>
                  <span class="pill ${typeCls}">${label}</span>
                </div>
                <div class="sub-txt">Sell <strong>${fmtStrike(r.short_strike)}${sideChar}</strong> / Buy <strong>${fmtStrike(r.long_strike)}${sideChar}</strong> (${fmtStrike(r.width)}w)</div>
                <div class="sub-txt">Exp <strong>${r.expiry}</strong> (${r.dte} DTE) · Spot ${fmtUsd(r.spot, 2)}</div>
              </div>
              <div style="text-align:right">
                <div class="pill pill-green">${fmtPct(r.ror, 1)} RoR</div>
                <div class="sub-txt" style="margin-top:3px"><strong>${fmtUsd(r.credit_usd, 0)}</strong> / ${fmtUsd(r.max_risk, 0)} risk</div>
              </div>
            </div>
            <div class="earn-row">${earningsBadgeHtml(r.next_earnings, r.days_to_earnings, r.earnings_before_expiry)}</div>
            <div class="metrics">
              <div class="m-item"><span class="m-lbl">Net Credit</span><span class="m-val pos">${fmtUsd(r.credit_usd, 0)} (${fmtPct(r.credit_pct_width, 0)}w)</span></div>
              <div class="m-item"><span class="m-lbl">Max Risk</span><span class="m-val">${fmtUsd(r.max_risk, 0)}</span></div>
              <div class="m-item"><span class="m-lbl">Ann. RoR</span><span class="m-val">${fmtPct(r.ann_ror, 0)}</span></div>
              <div class="m-item"><span class="m-lbl">POP / Short Δ</span><span class="m-val">${fmtPct(r.pop, 0)} / ${r.short_delta.toFixed(2)}Δ</span></div>
              <div class="m-item"><span class="m-lbl">Breakeven</span><span class="m-val">${fmtUsd(r.breakeven, 2)}</span></div>
              <div class="m-item"><span class="m-lbl">OTM / Short OI</span><span class="m-val">${fmtPct(r.otm_pct, 1)} / ${r.short_oi}</span></div>
            </div>
          </div>
        `;
      }).join("");
    }

    function renderOptions() {
      const q = document.getElementById("opt-search").value.trim().toUpperCase();
      const sortBy = document.getElementById("opt-sort").value;
      let rows = (DATA.options || []).slice();

      if (q) rows = rows.filter(r => r.ticker.includes(q));
      if (state.optSide !== "ALL") rows = rows.filter(r => r.side === state.optSide);
      if (state.optDte === "WEEKLY") rows = rows.filter(r => r.dte <= 14);
      if (state.optDte === "MONTHLY") rows = rows.filter(r => r.dte >= 25 && r.dte <= 48);
      rows = rows.filter(r => (r.collateral || 0) <= state.optCollat);
      if (state.optDelta === "SAFE") rows = rows.filter(r => r.abs_delta >= 0.12 && r.abs_delta <= 0.25);
      if (state.optDelta === "BAL") rows = rows.filter(r => r.abs_delta >= 0.25 && r.abs_delta <= 0.35);
      if (state.optNoEarn) rows = rows.filter(r => !r.earnings_before_expiry);

      rows.sort((a, b) => (b[sortBy] || 0) - (a[sortBy] || 0));

      if (state.optOnePerTicker) {
        const seen = new Set();
        rows = rows.filter(r => {
          const key = r.ticker + ":" + r.side;
          if (seen.has(key)) return false;
          seen.add(key);
          return true;
        });
      }

      const topYld = rows[0];
      const topCash = rows.slice().sort((a, b) => (b.premium_usd || 0) - (a.premium_usd || 0))[0];
      document.getElementById("opt-kpis").innerHTML = `
        <div class="kpi"><div class="kpi-label">Contracts Shown</div><div class="kpi-val">${rows.length}</div><div class="kpi-sub">from ${(DATA.options || []).length} liquid</div></div>
        <div class="kpi"><div class="kpi-label">Top Ann. Yield</div><div class="kpi-val pos">${topYld ? fmtPct(topYld.ann_yield, 0) : "-"}</div><div class="kpi-sub">${topYld ? topYld.ticker + " " + topYld.expiry : "-"}</div></div>
        <div class="kpi"><div class="kpi-label">Highest Cash</div><div class="kpi-val">${topCash ? fmtUsd(topCash.premium_usd, 0) : "-"}</div><div class="kpi-sub">${topCash ? topCash.ticker + " " + fmtStrike(topCash.strike) : "-"}</div></div>
        <div class="kpi"><div class="kpi-label">GARP Shortlist</div><div class="kpi-val">${(DATA.stocks || []).length}</div><div class="kpi-sub">of ${DATA.meta.universe_count || 503} S&amp;P 500</div></div>
      `;

      const list = document.getElementById("opt-list");
      if (!rows.length) {
        list.innerHTML = `<div class="empty">No option contracts match your current filters. Try raising max collateral or switching dates.</div>`;
        return;
      }

      list.innerHTML = rows.slice(0, 40).map(r => {
        const ivBadge = r.iv >= 0.90 ? "pill-amber" : "pill-blue";
        const sideBadge = r.side === "PUT" ? "pill-green" : "pill-blue";
        return `
          <div class="card">
            <div class="card-hdr">
              <div>
                <div class="ticker-badge">
                  <span>${r.ticker}</span>
                  <span class="pill ${sideBadge}">${r.side} ${fmtStrike(r.strike)}</span>
                </div>
                <div class="sub-txt">Exp <strong>${r.expiry}</strong> (${r.dte} DTE) · Spot ${fmtUsd(r.spot, 2)}</div>
              </div>
              <div style="text-align:right">
                <div class="pill ${ivBadge}">${fmtPct(r.ann_yield, 0)} ann.</div>
                <div class="sub-txt" style="margin-top:3px"><strong>${fmtUsd(r.premium_usd, 0)}</strong> cash</div>
              </div>
            </div>
            <div class="earn-row">${earningsBadgeHtml(r.next_earnings, r.days_to_earnings, r.earnings_before_expiry)}</div>
            <div class="metrics">
              <div class="m-item"><span class="m-lbl">Bid / Ask</span><span class="m-val">${fmtUsd(r.bid, 2)} / ${fmtUsd(r.ask, 2)}</span></div>
              <div class="m-item"><span class="m-lbl">Collateral</span><span class="m-val">${fmtUsd(r.collateral, 0)}</span></div>
              <div class="m-item"><span class="m-lbl">ROC / Trade</span><span class="m-val pos">${fmtPct(r.roc, 2)}</span></div>
              <div class="m-item"><span class="m-lbl">IV / Delta</span><span class="m-val">${fmtPct(r.iv, 0)} / ${r.delta.toFixed(2)}Δ</span></div>
              <div class="m-item"><span class="m-lbl">OTM Cushion</span><span class="m-val">${fmtPct(r.otm_pct, 1)}</span></div>
              <div class="m-item"><span class="m-lbl">OI / Vol</span><span class="m-val">${r.oi} / ${r.volume}</span></div>
            </div>
          </div>
        `;
      }).join("");
    }

    function renderStocks() {
      const q = document.getElementById("stk-search").value.trim().toLowerCase();
      const sortBy = document.getElementById("stk-sort").value;
      let rows = (DATA.stocks || []).slice();

      if (q) {
        rows = rows.filter(r =>
          (r.ticker || "").toLowerCase().includes(q) ||
          (r.name || "").toLowerCase().includes(q) ||
          (r.sector || "").toLowerCase().includes(q)
        );
      }
      if (state.stkTrend === "UP") rows = rows.filter(r => (r.pct_above_200dma ?? -99) >= 0);
      if (state.stkTrend === "PULLBACK") rows = rows.filter(r => (r.pct_above_200dma ?? 99) < 0);

      rows.sort((a, b) => {
        if (sortBy.endsWith("_asc")) {
          const k = sortBy.replace("_asc", "");
          return (a[k] ?? 9999) - (b[k] ?? 9999);
        }
        return (b[sortBy] ?? -9999) - (a[sortBy] ?? -9999);
      });

      const upCount = (DATA.stocks || []).filter(r => (r.pct_above_200dma ?? -1) >= 0).length;
      const avgPe = rows.length ? rows.reduce((s, r) => s + (r.forward_pe || 0), 0) / rows.length : 0;
      const soonEarn = rows.filter(r => r.days_to_earnings != null && r.days_to_earnings <= 30).length;
      document.getElementById("stk-kpis").innerHTML = `
        <div class="kpi"><div class="kpi-label">Showing</div><div class="kpi-val">${rows.length}</div><div class="kpi-sub">GARP passing stocks</div></div>
        <div class="kpi"><div class="kpi-label">Above 200DMA</div><div class="kpi-val pos">${upCount}</div><div class="kpi-sub">in uptrend</div></div>
        <div class="kpi"><div class="kpi-label">Avg Fwd P/E</div><div class="kpi-val">${avgPe.toFixed(1)}x</div><div class="kpi-sub">filtered group</div></div>
        <div class="kpi"><div class="kpi-label">Earnings ≤30d</div><div class="kpi-val warn">${soonEarn}</div><div class="kpi-sub">upcoming reports</div></div>
      `;

      const list = document.getElementById("stk-list");
      if (!rows.length) {
        list.innerHTML = `<div class="empty">No stocks match your filter.</div>`;
        return;
      }

      list.innerHTML = rows.map(r => {
        const up = (r.pct_above_200dma ?? 0) >= 0;
        const trendCls = up ? "pill-green" : "pill-red";
        return `
          <div class="card">
            <div class="card-hdr">
              <div>
                <div class="ticker-badge">
                  <span>${r.ticker}</span>
                  <span class="pill pill-blue">Score ${(r.garp_score || 0).toFixed(1)}</span>
                </div>
                <div class="sub-txt">${r.name} · ${r.sector}</div>
              </div>
              <div style="text-align:right">
                <div style="font-weight:800;font-size:1rem">${fmtUsd(r.price, 2)}</div>
                <span class="pill ${trendCls}">200D ${fmtPct(r.pct_above_200dma, 1, true)}</span>
              </div>
            </div>
            <div class="earn-row">${earningsBadgeHtml(r.next_earnings, r.days_to_earnings, false)}</div>
            <div class="metrics">
              <div class="m-item"><span class="m-lbl">Fwd P/E / PEG</span><span class="m-val">${r.forward_pe ? r.forward_pe.toFixed(1) + "x" : "-"} / ${r.effective_peg ? r.effective_peg.toFixed(2) : "-"}</span></div>
              <div class="m-item"><span class="m-lbl">Rev / EPS Gr</span><span class="m-val pos">${fmtPct(r.rev_growth_ttm, 1)} / ${fmtPct(r.eff_eps_growth, 1)}</span></div>
              <div class="m-item"><span class="m-lbl">OpMgn / ROIC</span><span class="m-val">${fmtPct(r.op_margin, 1)} / ${fmtPct(r.roic, 1)}</span></div>
              <div class="m-item"><span class="m-lbl">FCF Yield</span><span class="m-val">${fmtPct(r.fcf_yield, 1)}</span></div>
              <div class="m-item"><span class="m-lbl">Mkt Cap</span><span class="m-val">${r.market_cap_b ? "$" + Math.round(r.market_cap_b).toLocaleString() + "B" : "-"}</span></div>
              <div class="m-item"><span class="m-lbl">1Y Target</span><span class="m-val ${r.analyst_upside >= 0 ? 'pos' : 'neg'}">${fmtPct(r.analyst_upside, 1, true)}</span></div>
            </div>
          </div>
        `;
      }).join("");
    }

    function wireChips(containerId, onSelect, onToggle) {
      const box = document.getElementById(containerId);
      box.addEventListener("click", (e) => {
        const btn = e.target.closest(".chip");
        if (!btn) return;
        const toggleKey = btn.dataset.toggle;
        if (toggleKey) {
          state[toggleKey] = !state[toggleKey];
          const cls = toggleKey.includes("NoEarn") ? "active-green" : "active";
          btn.classList.toggle(cls, state[toggleKey]);
          if (onToggle) onToggle();
          return;
        }
        box.querySelectorAll(".chip").forEach(c => {
          if (!c.dataset.toggle) c.classList.remove("active");
        });
        btn.classList.add("active");
        onSelect(btn.dataset.val);
      });
    }

    function formatLocalTime(meta) {
      if (meta && meta.updated_utc) {
        const dt = new Date(meta.updated_utc);
        if (!isNaN(dt.getTime())) {
          return dt.toLocaleString(undefined, {
            month: "short",
            day: "numeric",
            hour: "numeric",
            minute: "2-digit",
          });
        }
      }
      return (meta && meta.updated_display) || "";
    }

    function updateHeaderAndViews() {
      document.getElementById("updated-stamp").textContent = "Updated " + formatLocalTime(DATA.meta);
      document.getElementById("research-content").innerHTML = simpleMarkdown(DATA.research_md);
      renderSpreads();
      renderOptions();
      renderStocks();
    }

    async function fetchLatestData(showFeedback = false) {
      const btn = document.getElementById("btn-refresh");
      if (showFeedback && btn) {
        btn.textContent = "↻ Updating...";
        btn.disabled = true;
      }
      try {
        const res = await fetch("./data.json?t=" + Date.now(), { cache: "no-store" });
        if (res.ok) {
          DATA = await res.json();
          updateHeaderAndViews();
        }
      } catch (_) {
        // Keep inline snapshot if offline/local file://
      } finally {
        if (showFeedback && btn) {
          btn.textContent = "✓ Updated";
          setTimeout(() => {
            btn.textContent = "↻ Refresh";
            btn.disabled = false;
          }, 1200);
        }
      }
    }

    let initialized = false;
    function init() {
      if (initialized) return;
      initialized = true;

      wireChips("spr-type-chips", v => { state.sprType = v; renderSpreads(); });
      wireChips("spr-dte-chips", v => { state.sprDte = v; renderSpreads(); });
      wireChips("spr-risk-chips", v => { state.sprMaxRisk = Number(v); renderSpreads(); });
      wireChips("spr-extra-chips", v => { state.sprDelta = v; renderSpreads(); }, renderSpreads);

      wireChips("opt-side-chips", v => { state.optSide = v; renderOptions(); });
      wireChips("opt-dte-chips", v => { state.optDte = v; renderOptions(); });
      wireChips("opt-collat-chips", v => { state.optCollat = Number(v); renderOptions(); });
      wireChips("opt-delta-chips", v => { state.optDelta = v; renderOptions(); }, renderOptions);

      wireChips("stk-trend-chips", v => { state.stkTrend = v; renderStocks(); });

      document.getElementById("spr-search").addEventListener("input", renderSpreads);
      document.getElementById("spr-sort").addEventListener("change", renderSpreads);
      document.getElementById("opt-search").addEventListener("input", renderOptions);
      document.getElementById("opt-sort").addEventListener("change", renderOptions);
      document.getElementById("stk-search").addEventListener("input", renderStocks);
      document.getElementById("stk-sort").addEventListener("change", renderStocks);
      document.getElementById("btn-refresh").addEventListener("click", () => fetchLatestData(true));

      document.querySelectorAll(".nav-btn").forEach(btn => {
        btn.addEventListener("click", () => {
          document.querySelectorAll(".nav-btn").forEach(b => b.classList.remove("active"));
          btn.classList.add("active");
          const tab = btn.dataset.tab;
          ["spreads", "options", "stocks", "research"].forEach(t => {
            document.getElementById("tab-" + t).classList.toggle("hidden", t !== tab);
          });
          window.scrollTo({ top: 0, behavior: "smooth" });
        });
      });

      updateHeaderAndViews();
    }

    init();
    fetchLatestData(false);
  </script>
</body>
</html>
"""


def main() -> None:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    stocks_csv = OUTPUT_DIR / "garp_shortlist.csv"
    all_csv = OUTPUT_DIR / "sp500_all.csv"
    options_csv = OUTPUT_DIR / "options_scan.csv"
    spreads_csv = OUTPUT_DIR / "credit_spreads.csv"
    research_md_path = OUTPUT_DIR / "deep_dive_research.md"

    stocks = clean_records(pd.read_csv(stocks_csv)) if stocks_csv.exists() else []
    options = clean_records(pd.read_csv(options_csv)) if options_csv.exists() else []
    spreads = clean_records(pd.read_csv(spreads_csv)) if spreads_csv.exists() else []
    universe_count = len(pd.read_csv(all_csv)) if all_csv.exists() else 503
    research_md = research_md_path.read_text(encoding="utf-8") if research_md_path.exists() else ""

    now_utc = datetime.now(timezone.utc)
    now_local = datetime.now()
    payload = {
        "meta": {
            "updated_utc": now_utc.isoformat(),
            "updated_display": now_local.strftime("%b %d, %I:%M %p"),
            "universe_count": universe_count,
            "shortlist_count": len(stocks),
            "options_count": len(options),
            "spreads_count": len(spreads),
        },
        "stocks": stocks,
        "options": options,
        "spreads": spreads,
        "research_md": research_md,
    }

    data_json_str = json.dumps(payload, separators=(",", ":"))
    (DOCS_DIR / "data.json").write_text(data_json_str, encoding="utf-8")

    safe_inline = data_json_str.replace("</script>", "<\\/script>")
    html = HTML_TEMPLATE.replace("__INLINE_DATA_PLACEHOLDER__", safe_inline)
    (DOCS_DIR / "index.html").write_text(html, encoding="utf-8")
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    print(f"[saved] {DOCS_DIR / 'index.html'} ({len(html):,} bytes)")
    print(f"[saved] {DOCS_DIR / 'data.json'} ({len(data_json_str):,} bytes) | spreads={len(spreads)} options={len(options)} stocks={len(stocks)}")


if __name__ == "__main__":
    main()
