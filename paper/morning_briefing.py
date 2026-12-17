#!/usr/bin/env python3
"""
Automated Pre-Market Morning Briefing Generator for SPY, QQQ, and ES/MES/NES.

Uses the exact Prior-Day OHLC + Overnight Liquidity Reclaim/Retest structure:
  - SPY & QQQ:
      * Long Trigger:  Top of Prior Day Body (max(PDO, PDC)) — Reclaim / Retest
      * Short Trigger: Bottom of Prior Day Body (min(PDO, PDC)) — Break / Retest
      * Stop Distance: Tight structural stop (~10% of Prior Day Range, clamped 0.08%..0.20% of price)
      * Long TP1/TP2:  Midpoint/PDH & PDH / Next Structural High (2-day High/Close or CamR4)
      * Short TP1/TP2: Midpoint/2-day Close & PDL / Overnight Low
  - ES / MES / NES:
      * Anchored to Globex Open, Prior Day Close (PDC), Prior Day High (PDH),
        Prior Day Low (PDL), Overnight High (ONH), and Overnight Low (ONL),
        rounded to 0.50 pt NES/ES ticks with R:R computed automatically.

Outputs:
  paper/morning_briefing.json  (consumed by build_dashboard.py -> Paper tab)
  paper/morning_briefing.txt   (Discord-style plain-text briefing)
"""

from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
OUT_JSON = BASE_DIR / "morning_briefing.json"
OUT_TXT = BASE_DIR / "morning_briefing.txt"
NY_TZ = ZoneInfo("America/New_York")
CT_TZ = ZoneInfo("America/Chicago")


def fetch_chart(sym: str, rng: str, interval: str, prepost: bool = True) -> list[dict[str, Any]]:
    pp = "true" if prepost else "false"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval={interval}&includePrePost={pp}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    res = data["chart"]["result"][0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(ts):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        dt_ny = datetime.fromtimestamp(t, tz=NY_TZ)
        bars.append(
            {
                "ts": int(t),
                "dt_ny": dt_ny,
                "date": dt_ny.strftime("%Y-%m-%d"),
                "hm": dt_ny.hour * 60 + dt_ny.minute,
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
            }
        )
    return bars


def round_tick(px: float, tick: float = 0.01) -> float:
    return round(round(px / tick) * tick, 2)


def build_etf_plan(sym: str) -> dict[str, Any]:
    daily = fetch_chart(sym, "3mo", "1d", prepost=False)
    intra = fetch_chart(sym, "5d", "15m", prepost=True)

    today_ny = datetime.now(NY_TZ).strftime("%Y-%m-%d")
    # Completed prior trading days strictly before today (or latest completed day if weekend/after close)
    hist = [b for b in daily if b["date"] < today_ny]
    if len(hist) < 25:
        hist = daily[:-1]
    prev = hist[-1]
    prev2 = hist[-2]

    closes = [b["close"] for b in hist]
    sma20 = sum(closes[-20:]) / 20.0
    sma50 = sum(closes[-50:]) / 50.0 if len(closes) >= 50 else sma20

    pdo, pdh, pdl, pdc = prev["open"], prev["high"], prev["low"], prev["close"]
    rng = max(pdh - pdl, pdc * 0.004)
    cam_r4 = pdc + rng * 1.1 / 2.0
    cam_s4 = pdc - rng * 1.1 / 2.0

    # Overnight / premarket bars since prev day 16:00 ET
    on_bars = [b for b in intra if (b["date"] == prev["date"] and b["hm"] >= 960) or (b["date"] == today_ny and b["hm"] < 570)]
    on_last = on_bars[-1]["close"] if on_bars else pdc
    on_high = max(b["high"] for b in on_bars) if on_bars else pdh
    on_low = min(b["low"] for b in on_bars) if on_bars else pdl

    # Triggers: Top & Bottom of prior day's candle body (if body is super thin <0.15%, widen slightly with PP/mid)
    body_top = max(pdo, pdc)
    body_bot = min(pdo, pdc)
    if (body_top - body_bot) < pdc * 0.0015:
        body_top = round_tick(pdc + 0.15 * rng)
        body_bot = round_tick(pdc - 0.15 * rng)

    long_entry = round_tick(body_top)
    short_entry = round_tick(body_bot)

    # Tight structural stop: ~10.5% of prior day's range, clamped 0.09%..0.22% of price
    stop_dist = max(pdc * 0.0009, min(pdc * 0.0022, 0.105 * rng))
    stop_dist = round_tick(stop_dist)
    long_stop = round_tick(long_entry - stop_dist)
    short_stop = round_tick(short_entry + stop_dist)

    # Long targets: PDH (or midpoint -> PDH if PDH is far) + next structural level above PDH
    dist_to_pdh = pdh - long_entry
    if dist_to_pdh >= stop_dist * 2.4:
        long_tp1 = round_tick((long_entry + pdh) / 2.0)
        long_tp2 = round_tick(pdh)
    else:
        long_tp1 = round_tick(max(pdh, long_entry + 1.6 * stop_dist))
        above_cands = [x for x in [cam_r4, prev2["high"], prev2["close"], pdh + 0.35 * rng] if x > long_tp1 + stop_dist]
        long_tp2 = round_tick(min(above_cands)) if above_cands else round_tick(long_tp1 + 2.0 * stop_dist)

    # Short targets: 2-day close / midpoint -> PDL / ONL
    dist_to_pdl = short_entry - pdl
    if dist_to_pdl >= stop_dist * 2.4:
        # Check if prev2 close sits nicely between short_entry and pdl
        if pdl + 0.5 * stop_dist < prev2["close"] < short_entry - 1.2 * stop_dist:
            short_tp1 = round_tick(prev2["close"])
        else:
            short_tp1 = round_tick((short_entry + pdl) / 2.0)
        short_tp2 = round_tick(pdl)
    else:
        short_tp1 = round_tick(min(pdl, short_entry - 1.6 * stop_dist))
        below_cands = [x for x in [cam_s4, prev2["low"], on_low, pdl - 0.35 * rng] if x < short_tp1 - stop_dist]
        short_tp2 = round_tick(max(below_cands)) if below_cands else round_tick(short_tp1 - 2.0 * stop_dist)

    l_rr1 = round((long_tp1 - long_entry) / max(long_entry - long_stop, 0.01), 1)
    l_rr2 = round((long_tp2 - long_entry) / max(long_entry - long_stop, 0.01), 1)
    s_rr1 = round((short_entry - short_tp1) / max(short_stop - short_entry, 0.01), 1)
    s_rr2 = round((short_entry - short_tp2) / max(short_stop - short_entry, 0.01), 1)

    return {
        "symbol": sym,
        "prev_date": prev["date"],
        "prev_open": round_tick(pdo),
        "prev_high": round_tick(pdh),
        "prev_low": round_tick(pdl),
        "prev_close": round_tick(pdc),
        "sma20": round(sma20, 2),
        "sma50": round(sma50, 2),
        "premarket_last": round_tick(on_last),
        "long": {"entry": long_entry, "stop": long_stop, "tp1": long_tp1, "tp2": long_tp2, "rr1": l_rr1, "rr2": l_rr2},
        "short": {"entry": short_entry, "stop": short_stop, "tp1": short_tp1, "tp2": short_tp2, "rr1": s_rr1, "rr2": s_rr2},
    }


def build_futures_plan(sym: str = "ES=F") -> dict[str, Any]:
    daily = fetch_chart(sym, "3mo", "1d", prepost=False)
    intra = fetch_chart(sym, "5d", "15m", prepost=True)

    today_ny = datetime.now(NY_TZ).strftime("%Y-%m-%d")
    hist = [b for b in daily if b["date"] < today_ny]
    if len(hist) < 25:
        hist = daily[:-1]
    prev = hist[-1]
    pdo, pdh, pdl, pdc = prev["open"], prev["high"], prev["low"], prev["close"]
    rng = max(pdh - pdl, 25.0)
    pp = (pdh + pdl + pdc) / 3.0

    # Globex overnight session: from prev day 18:00 ET up to today 09:29 ET
    on_bars = [b for b in intra if (b["date"] == prev["date"] and b["hm"] >= 1080) or (b["date"] == today_ny and b["hm"] < 570)]
    globex_open = round_tick(on_bars[0]["open"], 0.5) if on_bars else round_tick(pdc, 0.5)
    on_high = round_tick(max(b["high"] for b in on_bars), 0.5) if on_bars else round_tick(pdh, 0.5)
    on_low = round_tick(min(b["low"] for b in on_bars), 0.5) if on_bars else round_tick(pdl, 0.5)
    on_last = round_tick(on_bars[-1]["close"], 0.5) if on_bars else round_tick(pdc, 0.5)

    # Anchor pivot: Globex Open (or Pivot Point if Globex Open == PDC)
    pivot_anchor = globex_open
    if abs(pivot_anchor - pdc) < 4.0:
        pivot_anchor = round_tick(pp, 0.5)

    # Tight futures stop (~5-7% of prior range, clamped 4.0..12.0 pts, 0.5pt NES ticks)
    long_risk = round_tick(max(4.0, min(10.0, 0.07 * rng)), 0.5)
    short_risk = round_tick(max(5.0, min(12.0, 0.09 * rng)), 0.5)

    long_entry = pivot_anchor
    long_stop = round_tick(long_entry - long_risk, 0.5)
    # Long TP1/TP2: Prior Close / ONH / PDH (must be >= 1.5R above entry)
    up_levels = sorted(set(round_tick(x, 0.5) for x in [pdc, on_high, pdh, long_entry + 2.0 * long_risk] if x >= long_entry + 1.5 * long_risk))
    long_tp1 = up_levels[0]
    long_tp2 = up_levels[1] if len(up_levels) > 1 else round_tick(long_tp1 + 1.5 * long_risk, 0.5)

    short_reject = pivot_anchor
    short_entry = round_tick(pivot_anchor - 1.5, 0.5)
    short_stop = round_tick(short_entry + short_risk, 0.5)
    dn_levels = sorted(set(round_tick(x, 0.5) for x in [on_low, pdl, pdo, short_entry - 2.0 * short_risk] if x <= short_entry - 1.5 * short_risk), reverse=True)
    short_tp1 = dn_levels[0]
    short_tp2 = dn_levels[1] if len(dn_levels) > 1 else round_tick(short_tp1 - 1.5 * short_risk, 0.5)

    return {
        "symbol": "ES/MES/NES",
        "prev_date": prev["date"],
        "prev_close": round_tick(pdc, 0.5),
        "prev_high": round_tick(pdh, 0.5),
        "prev_low": round_tick(pdl, 0.5),
        "globex_open": globex_open,
        "on_high": on_high,
        "on_low": on_low,
        "on_last": on_last,
        "long": {
            "entry": long_entry,
            "stop": long_stop,
            "tp1": long_tp1,
            "tp2": long_tp2,
            "rr1": round((long_tp1 - long_entry) / max(long_entry - long_stop, 0.5), 1),
            "rr2": round((long_tp2 - long_entry) / max(long_entry - long_stop, 0.5), 1),
            "nes_risk_usd": round((long_entry - long_stop) * 0.50, 2),
        },
        "short": {
            "reject": short_reject,
            "entry": short_entry,
            "stop": short_stop,
            "tp1": short_tp1,
            "tp2": short_tp2,
            "rr1": round((short_entry - short_tp1) / max(short_stop - short_entry, 0.5), 1),
            "rr2": round((short_entry - short_tp2) / max(short_stop - short_entry, 0.5), 1),
            "nes_risk_usd": round((short_stop - short_entry) * 0.50, 2),
        },
    }


def determine_bias(spy: dict[str, Any], es: dict[str, Any]) -> str:
    above_50 = spy["prev_close"] > spy["sma50"]
    above_20 = spy["prev_close"] > spy["sma20"]
    pm_gap = (spy["premarket_last"] - spy["prev_close"]) / spy["prev_close"] * 100.0
    if above_50 and above_20:
        tone = "Constructive bullish trend (>20 & 50 SMA)"
    elif above_50:
        tone = "Mixed / choppy above 50 SMA"
    else:
        tone = "Cautious / bearish below 50 SMA — respect key reclaim/reject levels"
    return f"{tone} (Premarket SPY {pm_gap:+.2f}%)"


def format_text(payload: dict[str, Any]) -> str:
    spy = payload["spy"]
    qqq = payload["qqq"]
    es = payload["es"]
    lines = [
        f"{payload['date_display']} — MORNING BRIEFING",
        f"Bias: {payload['bias']}",
        "",
        "SPY",
        f"Long: Reclaim/retest ${spy['long']['entry']:.2f} | Stop ${spy['long']['stop']:.2f} | TP1 ${spy['long']['tp1']:.2f} / TP2 ${spy['long']['tp2']:.2f}",
        f"Short: Break/retest below ${spy['short']['entry']:.2f} | Stop ${spy['short']['stop']:.2f} | TP1 ${spy['short']['tp1']:.2f} / TP2 ${spy['short']['tp2']:.2f}",
        f"R:R: Long {spy['long']['rr1']} / {spy['long']['rr2']} | Short {spy['short']['rr1']} / {spy['short']['rr2']}",
        "",
        "QQQ",
        f"Long: Reclaim/retest ${qqq['long']['entry']:.2f} | Stop ${qqq['long']['stop']:.2f} | TP1 ${qqq['long']['tp1']:.2f} / TP2 ${qqq['long']['tp2']:.2f}",
        f"Short: Break/retest below ${qqq['short']['entry']:.2f} | Stop ${qqq['short']['stop']:.2f} | TP1 ${qqq['short']['tp1']:.2f} / TP2 ${qqq['short']['tp2']:.2f}",
        f"R:R: Long {qqq['long']['rr1']} / {qqq['long']['rr2']} | Short {qqq['short']['rr1']} / {qqq['short']['rr2']}",
        "",
        "ES / MES / NES (S&P 500 Futures)",
        f"Long: Reclaim/retest {es['long']['entry']:,.2f} | Stop {es['long']['stop']:,.2f} (-${es['long']['nes_risk_usd']:.2f}/NES) | TP1 {es['long']['tp1']:,.2f} / TP2 {es['long']['tp2']:,.2f}",
        f"Short: Reject {es['short']['reject']:,.2f}, retest below {es['short']['entry']:,.2f} | Stop {es['short']['stop']:,.2f} (-${es['short']['nes_risk_usd']:.2f}/NES) | TP1 {es['short']['tp1']:,.2f} / TP2 {es['short']['tp2']:,.2f}",
        f"R:R: Long {es['long']['rr1']} / {es['long']['rr2']} | Short {es['short']['rr1']} / {es['short']['rr2']}",
    ]
    return "\n".join(lines)


def main() -> None:
    now_ct = datetime.now(CT_TZ)
    spy = build_etf_plan("SPY")
    qqq = build_etf_plan("QQQ")
    es = build_futures_plan("ES=F")

    payload = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "date_display": now_ct.strftime("%b %d, %Y").upper(),
        "time_ct": now_ct.strftime("%I:%M %p %Z"),
        "bias": determine_bias(spy, es),
        "spy": spy,
        "qqq": qqq,
        "es": es,
    }
    txt = format_text(payload)
    payload["briefing_text"] = txt

    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    OUT_TXT.write_text(txt + "\n", encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
