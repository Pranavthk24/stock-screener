#!/usr/bin/env python3
"""
100% Native HAOS Live Structural Level, Market-Insight & Scorecard Bot (SPY, QQQ, ES/MES/NES).

Zero external dependencies, zero API keys, zero tokens needed!
Designed to run via Home Assistant `shell_command.check_market_levels`:
  - Prints a single clean JSON object to stdout for HAOS automation `response_variable`.
  - Updates persistent daily state in level_alert_state.json (deduplicates alerts).
  - Automatically grades every triggered alert (LONG_RECLAIM, SHORT_BREAK, ORH_BREAK, ORL_BREAK)
    through market close (TP1 / TP2 / STOP / EOD, plus MFE, MAE, and R-multiple) and appends
    completed results to `alert_scorecard.csv` for data-driven monthly tuning!
"""

from __future__ import annotations

import argparse
import csv
import json
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "level_alert_state.json"
SCORECARD_CSV = BASE_DIR / "alert_scorecard.csv"

NY_TZ = ZoneInfo("America/New_York")
CT_TZ = ZoneInfo("America/Chicago")

DASHBOARD_JSON_URL = "https://pranavthk24.github.io/stock-screener/data.json"
DASHBOARD_PAGE_URL = "https://pranavthk24.github.io/stock-screener/"
APPROACH_PCT = 0.0012

SCORECARD_FIELDS = [
    "date",
    "trigger_time_ct",
    "ticker",
    "signal_type",
    "side",
    "entry_px",
    "stop_px",
    "tp1_px",
    "tp2_px",
    "exit_px",
    "outcome",
    "pnl_pts",
    "pnl_pct",
    "r_mult",
    "mfe_pts",
    "mae_pts",
    "vwap_aligned",
    "vix_at_trigger",
]


def append_scorecard_row(row: dict[str, Any]) -> None:
    exists = SCORECARD_CSV.exists()
    with SCORECARD_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SCORECARD_FIELDS)
        if not exists:
            w.writeheader()
        w.writerow(row)


def read_scorecard_summary() -> dict[str, Any]:
    if not SCORECARD_CSV.exists():
        return {"total": 0, "wins": 0, "win_rate": 0.0, "avg_r": 0.0, "by_type": {}}
    rows = []
    with SCORECARD_CSV.open("r", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append(r)
    if not rows:
        return {"total": 0, "wins": 0, "win_rate": 0.0, "avg_r": 0.0, "by_type": {}}

    total = len(rows)
    wins = sum(1 for r in rows if float(r.get("pnl_pts", 0)) > 0)
    avg_r = sum(float(r.get("r_mult", 0)) for r in rows) / total
    by_type: dict[str, dict[str, Any]] = {}
    for r in rows:
        st = r.get("signal_type", "UNKNOWN")
        b = by_type.setdefault(st, {"n": 0, "w": 0, "sum_r": 0.0})
        b["n"] += 1
        if float(r.get("pnl_pts", 0)) > 0:
            b["w"] += 1
        b["sum_r"] += float(r.get("r_mult", 0))
    by_type_clean = {
        k: {"trades": v["n"], "win_pct": round(v["w"] / v["n"] * 100.0, 1), "avg_r": round(v["sum_r"] / v["n"], 2)}
        for k, v in by_type.items()
    }
    return {
        "total": total,
        "wins": wins,
        "win_rate": round(wins / total * 100.0, 1),
        "avg_r": round(avg_r, 2),
        "by_type": by_type_clean,
    }


def finalize_tracked_signals(st: dict[str, Any], dry_run: bool = False) -> None:
    """Write any unlogged tracked signals from st['tracked_signals'] into alert_scorecard.csv."""
    for sig_key, tr in list(st.get("tracked_signals", {}).items()):
        if tr.get("logged"):
            continue
        side = tr["side"]
        sign = 1.0 if side == "LONG" else -1.0
        entry = float(tr["entry_px"])
        stop = float(tr["stop_px"])
        risk = max(abs(entry - stop), 0.01)
        exit_px = float(tr.get("exit_px") or tr.get("last_px") or entry)
        outcome = tr.get("outcome", "OPEN")
        if outcome == "OPEN":
            outcome = "EOD_WIN" if (exit_px - entry) * sign > 0 else "EOD_LOSS"
        pnl_pts = round((exit_px - entry) * sign, 2)
        pnl_pct = round(pnl_pts / entry * 100.0, 3)
        r_mult = round(pnl_pts / risk, 2)
        mfe_pts = round(float(tr.get("mfe_pts", 0.0)), 2)
        mae_pts = round(float(tr.get("mae_pts", 0.0)), 2)

        row = {
            "date": tr["date"],
            "trigger_time_ct": tr["trigger_time_ct"],
            "ticker": tr["ticker"],
            "signal_type": tr["signal_type"],
            "side": side,
            "entry_px": round(entry, 2),
            "stop_px": round(stop, 2),
            "tp1_px": round(float(tr["tp1_px"]), 2),
            "tp2_px": round(float(tr["tp2_px"]), 2),
            "exit_px": round(exit_px, 2),
            "outcome": outcome,
            "pnl_pts": pnl_pts,
            "pnl_pct": pnl_pct,
            "r_mult": r_mult,
            "mfe_pts": mfe_pts,
            "mae_pts": mae_pts,
            "vwap_aligned": tr.get("vwap_aligned", True),
            "vix_at_trigger": tr.get("vix_at_trigger", ""),
        }
        if not dry_run:
            append_scorecard_row(row)
        tr["outcome"] = outcome
        tr["exit_px"] = round(exit_px, 2)
        tr["logged"] = True


def load_state(today: str, dry_run: bool = False) -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if st.get("date") == today:
                st.setdefault("tracked_signals", {})
                return st
            # Roll over previous trading day: finalize any unlogged signals before resetting!
            if st.get("tracked_signals"):
                finalize_tracked_signals(st, dry_run=dry_run)
        except Exception:
            pass
    return {
        "date": today,
        "fired_keys": [],
        "active_setups": {},
        "tracked_signals": {},
        "last_vwap_side": {},
        "recent_alerts": [],
    }


def save_state(st: dict[str, Any]) -> None:
    STATE_FILE.write_text(json.dumps(st, indent=2), encoding="utf-8")


def http_get_json(url: str, timeout: int = 12) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_5m_today(sym: str, today_ny: str) -> list[dict[str, Any]]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=5d&interval=5m&includePrePost=false"
    data = http_get_json(url)
    res = data["chart"]["result"][0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(ts):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        v = q["volume"][i] or 0
        if None in (o, h, l, c):
            continue
        dt_ny = datetime.fromtimestamp(t, tz=NY_TZ)
        if dt_ny.strftime("%Y-%m-%d") != today_ny:
            continue
        hm = dt_ny.hour * 60 + dt_ny.minute
        if sym != "ES=F" and not (570 <= hm < 960):
            continue
        bars.append(
            {
                "dt_ny": dt_ny,
                "hm": hm,
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
                "volume": float(v),
            }
        )
    return bars


def compute_intraday_metrics(bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not bars:
        return None
    cum_pv = 0.0
    cum_v = 0.0
    ema9 = bars[0]["close"]
    for b in bars:
        tp = (b["high"] + b["low"] + b["close"]) / 3.0
        vol = max(b["volume"], 1.0)
        cum_pv += tp * vol
        cum_v += vol
        ema9 = 0.2 * b["close"] + 0.8 * ema9

    last = bars[-1]
    vwap = cum_pv / cum_v if cum_v > 0 else last["close"]
    rth_bars = [b for b in bars if 570 <= b["hm"] < 960]
    or_bars = rth_bars[:3] if len(rth_bars) >= 3 else bars[:3]

    return {
        "price": round(last["close"], 2),
        "bar_high": round(last["high"], 2),
        "bar_low": round(last["low"], 2),
        "day_high": round(max(b["high"] for b in bars), 2),
        "day_low": round(min(b["low"] for b in bars), 2),
        "vwap": round(vwap, 2),
        "ema9": round(ema9, 2),
        "orh": round(max(b["high"] for b in or_bars), 2),
        "orl": round(min(b["low"] for b in or_bars), 2),
        "above_vwap": last["close"] >= vwap,
        "above_ema9": last["close"] >= ema9,
        "bar_time_ct": last["dt_ny"].astimezone(CT_TZ).strftime("%I:%M %p"),
        "bar_count": len(bars),
    }


def fetch_briefing() -> dict[str, Any]:
    data = http_get_json(f"{DASHBOARD_JSON_URL}?t={int(datetime.now().timestamp())}")
    return data.get("paper", {}).get("morning_briefing", {})


def fetch_vix() -> tuple[float | None, float | None]:
    try:
        d = http_get_json("https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX?range=5d&interval=1d")
        closes = [c for c in d["chart"]["result"][0]["indicators"]["quote"][0]["close"] if c is not None]
        if len(closes) >= 2:
            cur, prev = float(closes[-1]), float(closes[-2])
            return round(cur, 2), round((cur - prev) / prev * 100.0, 2)
    except Exception:
        pass
    return None, None


def build_pulse(metrics: dict[str, dict[str, Any]], vix_val: float | None, vix_chg: float | None) -> tuple[str, str]:
    spy = metrics.get("SPY")
    qqq = metrics.get("QQQ")
    if spy and qqq:
        if spy["above_vwap"] and qqq["above_vwap"]:
            tone = "Buyers in control (SPY & QQQ above VWAP)"
        elif (not spy["above_vwap"]) and (not qqq["above_vwap"]):
            tone = "Sellers in control (SPY & QQQ below VWAP)"
        else:
            tone = "Mixed / choppy tape (SPY & QQQ split on VWAP)"
    elif spy:
        tone = "SPY Above VWAP" if spy["above_vwap"] else "SPY Below VWAP"
    else:
        tone = "Market Closed / Pre-Open"

    parts = []
    if spy:
        parts.append(f"SPY ${spy['price']:.2f} (VWAP ${spy['vwap']:.2f})")
    if qqq:
        parts.append(f"QQQ ${qqq['price']:.2f} (VWAP ${qqq['vwap']:.2f})")
    if metrics.get("ES"):
        es = metrics["ES"]
        parts.append(f"ES {es['price']:,.2f} (VWAP {es['vwap']:,.2f})")
    if vix_val is not None and vix_chg is not None:
        parts.append(f"VIX {vix_val:.2f} ({vix_chg:+.1f}%)")
    return tone, " | ".join(parts)


def register_tracked_signal(
    st: dict[str, Any],
    sig_key: str,
    date_str: str,
    time_ct: str,
    ticker: str,
    signal_type: str,
    side: str,
    entry_px: float,
    stop_px: float,
    tp1_px: float,
    tp2_px: float,
    vwap_aligned: bool,
    vix_val: float | None,
) -> None:
    if sig_key in st["tracked_signals"]:
        return
    st["tracked_signals"][sig_key] = {
        "date": date_str,
        "trigger_time_ct": time_ct,
        "ticker": ticker,
        "signal_type": signal_type,
        "side": side,
        "entry_px": round(entry_px, 2),
        "stop_px": round(stop_px, 2),
        "tp1_px": round(tp1_px, 2),
        "tp2_px": round(tp2_px, 2),
        "last_px": round(entry_px, 2),
        "exit_px": None,
        "outcome": "OPEN",
        "mfe_pts": 0.0,
        "mae_pts": 0.0,
        "vwap_aligned": vwap_aligned,
        "vix_at_trigger": vix_val if vix_val is not None else "",
        "logged": False,
    }


def update_tracked_signals(st: dict[str, Any], metrics: dict[str, dict[str, Any]]) -> None:
    """Update MFE, MAE, and TP1/TP2/STOP outcomes for every active tracked signal."""
    for tr in st.get("tracked_signals", {}).values():
        if tr.get("logged"):
            continue
        m = metrics.get(tr["ticker"])
        if not m:
            continue
        tr["last_px"] = m["price"]
        entry = float(tr["entry_px"])
        stop = float(tr["stop_px"])
        tp1 = float(tr["tp1_px"])
        tp2 = float(tr["tp2_px"])
        bh, bl = float(m["bar_high"]), float(m["bar_low"])

        if tr["side"] == "LONG":
            tr["mfe_pts"] = max(float(tr["mfe_pts"]), bh - entry)
            tr["mae_pts"] = min(float(tr["mae_pts"]), bl - entry)
            if tr["outcome"] == "OPEN":
                if bl <= stop:
                    tr["outcome"], tr["exit_px"] = "STOP_HIT", stop
                elif bh >= tp2:
                    tr["outcome"], tr["exit_px"] = "TP2_HIT", tp2
                elif bh >= tp1:
                    tr["outcome"], tr["exit_px"] = "TP1_HIT", tp1
            elif tr["outcome"] == "TP1_HIT" and bh >= tp2:
                tr["outcome"], tr["exit_px"] = "TP2_HIT", tp2
        else:
            tr["mfe_pts"] = max(float(tr["mfe_pts"]), entry - bl)
            tr["mae_pts"] = min(float(tr["mae_pts"]), entry - bh)
            if tr["outcome"] == "OPEN":
                if bh >= stop:
                    tr["outcome"], tr["exit_px"] = "STOP_HIT", stop
                elif bl <= tp2:
                    tr["outcome"], tr["exit_px"] = "TP2_HIT", tp2
                elif bl <= tp1:
                    tr["outcome"], tr["exit_px"] = "TP1_HIT", tp1
            elif tr["outcome"] == "TP1_HIT" and bl <= tp2:
                tr["outcome"], tr["exit_px"] = "TP2_HIT", tp2


def run(dry_run: bool = False) -> dict[str, Any]:
    now_ny = datetime.now(NY_TZ)
    now_ct = datetime.now(CT_TZ)
    today_ny = now_ny.strftime("%Y-%m-%d")
    time_ct_str = now_ct.strftime("%I:%M %p")
    st = load_state(today_ny, dry_run=dry_run)
    mb = fetch_briefing()

    sym_map = {"SPY": ("SPY", mb.get("spy")), "QQQ": ("QQQ", mb.get("qqq")), "ES": ("ES=F", mb.get("es"))}
    metrics: dict[str, dict[str, Any]] = {}
    for label, (yf_sym, _plan) in sym_map.items():
        try:
            bars = fetch_5m_today(yf_sym, today_ny)
            m = compute_intraday_metrics(bars)
            if m:
                metrics[label] = m
        except Exception:
            pass

    vix_val, vix_chg = fetch_vix()
    tone, detail_line = build_pulse(metrics, vix_val, vix_chg)
    new_alerts: list[dict[str, Any]] = []

    def emit(key: str, title: str, message: str, priority: str = "high") -> bool:
        if key in st["fired_keys"]:
            return False
        st["fired_keys"].append(key)
        item = {
            "time": time_ct_str,
            "title": title,
            "message": message,
            "priority": priority,
            "tag": key.lower(),
            "url": DASHBOARD_PAGE_URL,
        }
        new_alerts.append(item)
        st["recent_alerts"] = ([item] + st.get("recent_alerts", []))[:15]
        return True

    # First update MFE/MAE/outcomes on any signals already triggered earlier today
    update_tracked_signals(st, metrics)

    for label, (_yf_sym, plan) in sym_map.items():
        m = metrics.get(label)
        if not m or not plan:
            continue
        px, bh, bl = m["price"], m["bar_high"], m["bar_low"]
        L, S = plan["long"], plan["short"]
        is_fut = label == "ES"
        fmt = (lambda v: f"{v:,.2f}") if is_fut else (lambda v: f"${v:.2f}")
        disp = "ES/NES" if is_fut else label

        # 1) Approaching Level Heads-Up
        if abs(px - L["entry"]) / L["entry"] <= APPROACH_PCT and f"{label}_LONG_TRIG" not in st["fired_keys"]:
            emit(
                f"{label}_LONG_NEAR",
                f"👀 {disp} Near LONG {fmt(L['entry'])}",
                f"Now {fmt(px)} · Watch hold/reclaim. Stop {fmt(L['stop'])} | TP1 {fmt(L['tp1'])}. {tone}",
                priority="normal",
            )
        if abs(px - S["entry"]) / S["entry"] <= APPROACH_PCT and f"{label}_SHORT_TRIG" not in st["fired_keys"]:
            emit(
                f"{label}_SHORT_NEAR",
                f"👀 {disp} Near SHORT {fmt(S['entry'])}",
                f"Now {fmt(px)} · Watch reject/break. Stop {fmt(S['stop'])} | TP1 {fmt(S['tp1'])}. {tone}",
                priority="normal",
            )

        # 2) Long Reclaim / Short Break Confirmed
        if bl <= L["entry"] * (1.0 + APPROACH_PCT * 0.5) and px >= L["entry"] and m["bar_count"] >= 2:
            if emit(
                f"{label}_LONG_TRIG",
                f"🟢 {disp} LONG RECLAIM @ {fmt(px)}",
                f"Held {fmt(L['entry'])} | Stop {fmt(L['stop'])} | TP1 {fmt(L['tp1'])} / TP2 {fmt(L['tp2'])}. {tone}",
                priority="high",
            ):
                st["active_setups"][label] = {"side": "LONG", "entry": L["entry"], "stop": L["stop"], "tp1": L["tp1"], "tp2": L["tp2"]}
                register_tracked_signal(st, f"{label}_LONG_TRIG", today_ny, time_ct_str, label, "LONG_RECLAIM", "LONG", px, L["stop"], L["tp1"], L["tp2"], m["above_vwap"], vix_val)

        if bh >= S["entry"] * (1.0 - APPROACH_PCT * 0.5) and px <= S["entry"] and m["bar_count"] >= 2:
            if emit(
                f"{label}_SHORT_TRIG",
                f"🔴 {disp} SHORT BREAK @ {fmt(px)}",
                f"Rejected {fmt(S['entry'])} | Stop {fmt(S['stop'])} | TP1 {fmt(S['tp1'])} / TP2 {fmt(S['tp2'])}. {tone}",
                priority="high",
            ):
                st["active_setups"][label] = {"side": "SHORT", "entry": S["entry"], "stop": S["stop"], "tp1": S["tp1"], "tp2": S["tp2"]}
                register_tracked_signal(st, f"{label}_SHORT_TRIG", today_ny, time_ct_str, label, "SHORT_BREAK", "SHORT", px, S["stop"], S["tp1"], S["tp2"], not m["above_vwap"], vix_val)

        # 3) Active Setup Follow-Up (TP1 / TP2 / Stop)
        act = st["active_setups"].get(label)
        if act:
            if act["side"] == "LONG":
                if bh >= act["tp1"]:
                    emit(f"{label}_LONG_TP1", f"🎯 {disp} LONG HIT TP1 {fmt(act['tp1'])}", f"Reached {fmt(bh)} — consider locking profit / moving stop to BE ({fmt(act['entry'])}).", "high")
                if bh >= act["tp2"]:
                    emit(f"{label}_LONG_TP2", f"🏆 {disp} LONG HIT TP2 {fmt(act['tp2'])}", f"Full target reached ({fmt(bh)})!", "high")
                if bl <= act["stop"]:
                    emit(f"{label}_LONG_STOP", f"🛑 {disp} LONG STOPPED ({fmt(act['stop'])})", f"Broke stop {fmt(act['stop'])} (low {fmt(bl)}).", "high")
            else:
                if bl <= act["tp1"]:
                    emit(f"{label}_SHORT_TP1", f"🎯 {disp} SHORT HIT TP1 {fmt(act['tp1'])}", f"Reached {fmt(bl)} — consider locking profit / moving stop to BE ({fmt(act['entry'])}).", "high")
                if bl <= act["tp2"]:
                    emit(f"{label}_SHORT_TP2", f"🏆 {disp} SHORT HIT TP2 {fmt(act['tp2'])}", f"Full target reached ({fmt(bl)})!", "high")
                if bh >= act["stop"]:
                    emit(f"{label}_SHORT_STOP", f"🛑 {disp} SHORT STOPPED ({fmt(act['stop'])})", f"Hit stop {fmt(act['stop'])} (high {fmt(bh)}).", "high")

        # 4) 15-Min Opening Range Breakout with VWAP Confluence (after 9:45 AM ET)
        if m["bar_count"] >= 4:
            or_rng = max(m["orh"] - m["orl"], px * 0.002)
            if px > m["orh"] and m["above_vwap"] and m["above_ema9"]:
                if emit(
                    f"{label}_ORH_BREAK",
                    f"🚀 {disp} Broke 15m High ({fmt(m['orh'])})",
                    f"Now {fmt(px)} above VWAP {fmt(m['vwap'])}. Stop ref: VWAP/ORL {fmt(m['orl'])}. {tone}",
                    priority="high",
                ):
                    stop_ref = min(m["vwap"], m["orh"] - 0.5 * or_rng)
                    risk = max(px - stop_ref, 0.5 if is_fut else 0.30)
                    register_tracked_signal(st, f"{label}_ORH_BREAK", today_ny, time_ct_str, label, "ORH_BREAK", "LONG", px, stop_ref, px + 1.5 * risk, px + 2.5 * risk, True, vix_val)
            elif px < m["orl"] and (not m["above_vwap"]) and (not m["above_ema9"]):
                if emit(
                    f"{label}_ORL_BREAK",
                    f"📉 {disp} Broke 15m Low ({fmt(m['orl'])})",
                    f"Now {fmt(px)} below VWAP {fmt(m['vwap'])}. Stop ref: VWAP/ORH {fmt(m['orh'])}. {tone}",
                    priority="high",
                ):
                    stop_ref = max(m["vwap"], m["orl"] + 0.5 * or_rng)
                    risk = max(stop_ref - px, 0.5 if is_fut else 0.30)
                    register_tracked_signal(st, f"{label}_ORL_BREAK", today_ny, time_ct_str, label, "ORL_BREAK", "SHORT", px, stop_ref, px - 1.5 * risk, px - 2.5 * risk, True, vix_val)

        # 5) SPY Intraday VWAP Flip Insight
        if label == "SPY" and m["bar_count"] >= 4:
            cur_side = "ABOVE" if m["above_vwap"] else "BELOW"
            prev_side = st["last_vwap_side"].get("SPY")
            if prev_side and prev_side != cur_side:
                msg_dir = "Reclaimed ABOVE VWAP 🟢" if cur_side == "ABOVE" else "Lost BELOW VWAP 🔴"
                emit(
                    f"SPY_VWAP_{cur_side}_{m['bar_time_ct']}",
                    f"📊 SPY {msg_dir} ({fmt(px)})",
                    f"Crossed VWAP {fmt(m['vwap'])}. {tone} | {detail_line}",
                    priority="normal",
                )
            st["last_vwap_side"]["SPY"] = cur_side

    if vix_val is not None and vix_chg is not None and vix_chg >= 5.0:
        emit("VIX_SPIKE_5PCT", f"⚠️ VIX Spike {vix_val:.2f} ({vix_chg:+.1f}%)", f"Volatility expanding — expect wider swings. {tone}", "high")

    # Automatically finalize & log today's scorecard at market close (>= 3:58 PM ET / 2:58 PM CT)
    ny_hm = now_ny.hour * 60 + now_ny.minute
    if ny_hm >= 15 * 60 + 58:
        finalize_tracked_signals(st, dry_run=dry_run)

    if not dry_run:
        save_state(st)

    levels_summary = {}
    for k, lbl in [("spy", "SPY"), ("qqq", "QQQ"), ("es", "ES")]:
        pl = mb.get(k)
        m = metrics.get(lbl)
        if pl:
            levels_summary[lbl] = {
                "price": m["price"] if m else None,
                "vwap": m["vwap"] if m else None,
                "orh": m["orh"] if m else None,
                "orl": m["orl"] if m else None,
                "long_entry": pl["long"]["entry"],
                "long_stop": pl["long"]["stop"],
                "long_tp1": pl["long"]["tp1"],
                "short_entry": pl["short"]["entry"],
                "short_stop": pl["short"]["stop"],
                "short_tp1": pl["short"]["tp1"],
            }

    return {
        "updated": now_ct.strftime("%b %d, %I:%M %p"),
        "tone": tone,
        "summary": detail_line,
        "vix": f"{vix_val:.2f} ({vix_chg:+.1f}%)" if vix_val is not None and vix_chg is not None else "N/A",
        "levels": levels_summary,
        "alerts": new_alerts,
        "alert_count": len(st["recent_alerts"]),
        "recent": st["recent_alerts"][:10],
        "scorecard": read_scorecard_summary(),
    }


def main() -> None:
    p = argparse.ArgumentParser(description="HAOS Native Live Level, Insight & Scorecard Bot")
    p.add_argument("--dry-run", action="store_true", help="Do not persist state or write scorecard CSV")
    p.add_argument("--pretty", action="store_true", help="Pretty-print JSON for terminal inspection")
    args = p.parse_args()

    out = run(dry_run=args.dry_run)
    if args.pretty:
        print(json.dumps(out, indent=2))
    else:
        print(json.dumps(out, separators=(",", ":")))


if __name__ == "__main__":
    main()
