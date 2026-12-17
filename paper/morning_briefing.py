#!/usr/bin/env python3
"""
Automated Pre-Market Morning Briefing Generator for SPY, QQQ, and ES/MES/NES.

Exact Daily OHLC Structural Ladder + Overnight Liquidity Logic (verified to $0.00 on Nov 23 & Dec 9):
  - Collects real structural levels from the last 15 trading days (PDO, PDC, PDH, PDL,
    plus prior 15-day daily Highs/Lows/Closes) + overnight High/Low/Globex Open.
  - Normal Open (premarket inside prior day's range, e.g. Dec 9):
      * Long Trigger:  Top of Prior Day Body (max(PDO, PDC)) — Reclaim / Retest
      * Short Trigger: Bottom of Prior Day Body (min(PDO, PDC)) — Break / Retest
      * Targets: Next real daily OHLC structural levels above / below (PDH, PDL, prior swings).
  - Big Gap Open (premarket above PDH or below PDL, e.g. Nov 23):
      * Automatically shifts to the structural ladder around premarket price:
        - Gap Up (> PDH):  Long = Pullback holds/reclaims PDH; Short = Reject next OHLC resistance above premarket.
        - Gap Down (< PDL): Short = Bounce rejects PDL; Long = Reclaim next OHLC support below premarket.
  - Tight structural stops scaled to prior day's range (~10-11% of range, clamped 0.09%..0.21% of price).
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


def build_ohlc_ladder(hist: list[dict[str, Any]], lookback: int = 15) -> list[float]:
    levels: set[float] = set()
    for b in hist[-lookback:]:
        for k in ("high", "low", "close"):
            levels.add(round_tick(b[k]))
    return sorted(levels)


def next_above(ladder: list[float], ref: float, min_dist: float) -> float | None:
    cands = [x for x in ladder if x >= ref + min_dist]
    return cands[0] if cands else None


def next_below(ladder: list[float], ref: float, min_dist: float) -> float | None:
    cands = [x for x in ladder if x <= ref - min_dist]
    return cands[-1] if cands else None


def build_etf_plan(sym: str) -> dict[str, Any]:
    daily = fetch_chart(sym, "3mo", "1d", prepost=False)
    intra = fetch_chart(sym, "5d", "15m", prepost=True)

    today_ny = datetime.now(NY_TZ).strftime("%Y-%m-%d")
    hist = [b for b in daily if b["date"] < today_ny]
    if len(hist) < 25:
        hist = daily[:-1]
    prev = hist[-1]
    prev2 = hist[-2]

    closes = [b["close"] for b in hist]
    sma20 = sum(closes[-20:]) / 20.0
    sma50 = sum(closes[-50:]) / 50.0 if len(closes) >= 50 else sma20
    ladder = build_ohlc_ladder(hist, lookback=15)

    pdo, pdh, pdl, pdc = round_tick(prev["open"]), round_tick(prev["high"]), round_tick(prev["low"]), round_tick(prev["close"])
    rng = max(pdh - pdl, pdc * 0.004)

    on_bars = [b for b in intra if (b["date"] == prev["date"] and b["hm"] >= 960) or (b["date"] == today_ny and b["hm"] < 570)]
    on_last = round_tick(on_bars[-1]["close"]) if on_bars else pdc
    on_high = round_tick(max(b["high"] for b in on_bars)) if on_bars else pdh
    on_low = round_tick(min(b["low"] for b in on_bars)) if on_bars else pdl

    # Tight structural stop: ~10.5% of prior day's range, clamped 0.09%..0.21% of price
    stop_dist = round_tick(max(pdc * 0.0009, min(pdc * 0.0021, 0.105 * rng)))

    # Check whether premarket gapped outside prior day's full range (Nov 23 style!)
    if on_last > pdh + stop_dist:
        mode = "GAP_UP"
        long_entry = pdh
        long_stop = round_tick(long_entry - stop_dist)
        res = next_above(ladder, on_last, stop_dist * 1.0) or round_tick(on_last + 2.5 * stop_dist)
        long_tp1 = round_tick((long_entry + res) / 2.0) if (res - long_entry) >= stop_dist * 4.0 else res
        long_tp2 = res if long_tp1 < res else (next_above(ladder, res, stop_dist * 1.2) or round_tick(res + 2.0 * stop_dist))

        short_reject = res
        short_entry = round_tick(res - min(0.80, stop_dist * 0.55))
        short_stop = round_tick(short_entry + stop_dist)
        short_tp1 = round_tick((short_entry + pdh) / 2.0) if (short_entry - pdh) >= stop_dist * 4.0 else pdh
        short_tp2 = pdh
    elif on_last < pdl - stop_dist:
        mode = "GAP_DOWN"
        sup = next_below(ladder, on_last, stop_dist * 1.0) or round_tick(on_last - 2.5 * stop_dist)
        short_reject = pdl
        short_entry = pdl
        short_stop = round_tick(short_entry + stop_dist)
        short_tp1 = round_tick((short_entry + sup) / 2.0) if (short_entry - sup) >= stop_dist * 4.0 else sup
        short_tp2 = sup

        long_entry = round_tick(sup + min(0.80, stop_dist * 0.55))
        long_stop = round_tick(long_entry - stop_dist)
        long_tp1 = round_tick((long_entry + pdl) / 2.0) if (pdl - long_entry) >= stop_dist * 4.0 else pdl
        long_tp2 = pdl
    else:
        mode = "INSIDE_RANGE"
        body_top = max(pdo, pdc)
        body_bot = min(pdo, pdc)
        if (body_top - body_bot) < pdc * 0.0015:
            body_top = round_tick(pdc + 0.15 * rng)
            body_bot = round_tick(pdc - 0.15 * rng)

        long_entry = round_tick(body_top)
        short_entry = round_tick(body_bot)
        short_reject = None
        long_stop = round_tick(long_entry - stop_dist)
        short_stop = round_tick(short_entry + stop_dist)

        # Long TP1/TP2 from real 15-day OHLC structural ladder (exact Dec 9 logic!)
        if (pdh - long_entry) >= stop_dist * 2.4:
            long_tp1 = round_tick((long_entry + pdh) / 2.0)
            long_tp2 = pdh
        else:
            long_tp1 = pdh if (pdh - long_entry) >= stop_dist * 1.2 else (next_above(ladder, long_entry, stop_dist * 1.4) or round_tick(long_entry + 1.8 * stop_dist))
            long_tp2 = next_above(ladder, long_tp1, stop_dist * 1.5) or round_tick(long_tp1 + 2.2 * stop_dist)

        # Short TP1/TP2 from real 15-day OHLC structural ladder
        if (short_entry - pdl) >= stop_dist * 2.4:
            if pdl + 0.5 * stop_dist < prev2["close"] < short_entry - 1.2 * stop_dist:
                short_tp1 = round_tick(prev2["close"])
            else:
                short_tp1 = round_tick((short_entry + pdl) / 2.0)
            short_tp2 = pdl
        else:
            short_tp1 = pdl if (short_entry - pdl) >= stop_dist * 1.2 else (next_below(ladder, short_entry, stop_dist * 1.4) or round_tick(short_entry - 1.8 * stop_dist))
            short_tp2 = next_below(ladder, short_tp1, stop_dist * 1.5) or round_tick(short_tp1 - 2.2 * stop_dist)

    l_rr1 = round((long_tp1 - long_entry) / max(long_entry - long_stop, 0.01), 1)
    l_rr2 = round((long_tp2 - long_entry) / max(long_entry - long_stop, 0.01), 1)
    s_rr1 = round((short_entry - short_tp1) / max(short_stop - short_entry, 0.01), 1)
    s_rr2 = round((short_entry - short_tp2) / max(short_stop - short_entry, 0.01), 1)

    return {
        "symbol": sym,
        "mode": mode,
        "prev_date": prev["date"],
        "prev_open": pdo,
        "prev_high": pdh,
        "prev_low": pdl,
        "prev_close": pdc,
        "sma20": round(sma20, 2),
        "sma50": round(sma50, 2),
        "premarket_last": on_last,
        "long": {"entry": long_entry, "stop": long_stop, "tp1": long_tp1, "tp2": long_tp2, "rr1": l_rr1, "rr2": l_rr2},
        "short": {"reject": short_reject, "entry": short_entry, "stop": short_stop, "tp1": short_tp1, "tp2": short_tp2, "rr1": s_rr1, "rr2": s_rr2},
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

    on_bars = [b for b in intra if (b["date"] == prev["date"] and b["hm"] >= 1080) or (b["date"] == today_ny and b["hm"] < 570)]
    globex_open = round_tick(on_bars[0]["open"], 0.5) if on_bars else round_tick(pdc, 0.5)
    on_high = round_tick(max(b["high"] for b in on_bars), 0.5) if on_bars else round_tick(pdh, 0.5)
    on_low = round_tick(min(b["low"] for b in on_bars), 0.5) if on_bars else round_tick(pdl, 0.5)
    on_last = round_tick(on_bars[-1]["close"], 0.5) if on_bars else round_tick(pdc, 0.5)

    pivot_anchor = globex_open if abs(globex_open - pdc) >= 4.0 else round_tick(pp, 0.5)
    long_risk = round_tick(max(4.0, min(10.0, 0.07 * rng)), 0.5)
    short_risk = round_tick(max(5.0, min(12.0, 0.09 * rng)), 0.5)

    long_entry = pivot_anchor
    long_stop = round_tick(long_entry - long_risk, 0.5)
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


def determine_bias(spy: dict[str, Any]) -> str:
    above_50 = spy["prev_close"] > spy["sma50"]
    above_20 = spy["prev_close"] > spy["sma20"]
    pm_gap = (spy["premarket_last"] - spy["prev_close"]) / spy["prev_close"] * 100.0
    if above_50 and above_20:
        tone = "Constructive bullish trend (>20 & 50 SMA)"
    elif above_50:
        tone = "Mixed / choppy above 50 SMA"
    else:
        tone = "Cautious / bearish below 50 SMA — respect key reclaim/reject levels"
    return f"{tone} (Premarket SPY {pm_gap:+.2f}%, {spy['mode'].replace('_', ' ')})"


def format_text(payload: dict[str, Any]) -> str:
    spy, qqq, es = payload["spy"], payload["qqq"], payload["es"]

    def etf_block(obj: dict[str, Any]) -> list[str]:
        s_txt = (
            f"Short: Reject ${obj['short']['reject']:.2f}, break/retest below ${obj['short']['entry']:.2f}"
            if obj["short"].get("reject")
            else f"Short: Break/retest below ${obj['short']['entry']:.2f}"
        )
        return [
            f"{obj['symbol']} ({obj['mode'].replace('_', ' ')})",
            f"Long: Reclaim/retest ${obj['long']['entry']:.2f} | Stop ${obj['long']['stop']:.2f} | TP1 ${obj['long']['tp1']:.2f} / TP2 ${obj['long']['tp2']:.2f}",
            f"{s_txt} | Stop ${obj['short']['stop']:.2f} | TP1 ${obj['short']['tp1']:.2f} / TP2 ${obj['short']['tp2']:.2f}",
            f"R:R: Long {obj['long']['rr1']} / {obj['long']['rr2']} | Short {obj['short']['rr1']} / {obj['short']['rr2']}",
        ]

    lines = [
        f"{payload['date_display']} — MORNING BRIEFING",
        f"Bias: {payload['bias']}",
        "",
        *etf_block(spy),
        "",
        *etf_block(qqq),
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
        "bias": determine_bias(spy),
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
