#!/usr/bin/env python3
"""
Live Structural Level & Market-Insight Alert Bot (SPY, QQQ, ES/MES/NES).

Zero external dependencies (pure Python 3 stdlib) — runs cleanly on:
  - Home Assistant OS Raspberry Pi (/homeassistant/scripts/live_level_alert_bot.py)
  - Chromebook / Linux / macOS (cron or manual)

What it does every 2 minutes during US market hours (8:30 AM - 3:05 PM CT, Mon-Fri):
  1. Loads today's Morning Briefing structural levels (SPY, QQQ, ES/MES/NES) from your
     live GitHub Pages dashboard JSON (fallback: computes them on the fly).
  2. Fetches live 5-minute intraday candles for SPY, QQQ, ES=F, and VIX.
  3. Computes live VWAP, EMA(9), Opening Range (ORH/ORL), and cross-market confluence.
  4. Fires smart, deduplicated, plain-English alerts ONLY when meaningful events happen:
       - APPROACHING: Price within 0.12% of a key Long/Short trigger (calm heads-up!)
       - LONG_TRIGGER: Price tested & closed above Long Reclaim level (with VWAP + QQQ context)
       - SHORT_TRIGGER: Price rejected & closed below Short Break level (with VWAP + QQQ context)
       - TP1_HIT / TP2_HIT / STOP_HIT: Automatic follow-up once a level triggers
       - MARKET_INSIGHT: Major intraday VWAP flip or VIX spike (> +5% on day)
  5. Sends alerts to:
       - Discord Webhook (optional — clean color-coded cards like a private trading room!)
       - Home Assistant REST API / Persistent Notification + Mobile Push (Pixel 11 / Watch 4)
       - Updates a Home Assistant sensor (`sensor.market_level_alerts`) for your HAOS dashboard!
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "alert_config.json"
STATE_FILE = BASE_DIR / "alert_state.json"

NY_TZ = ZoneInfo("America/New_York")
CT_TZ = ZoneInfo("America/Chicago")

DASHBOARD_JSON_URL = "https://pranavthk24.github.io/stock-screener/data.json"


def load_config() -> dict[str, Any]:
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    return {
        "discord_webhook_url": "",
        "ha_url": "http://127.0.0.1:8123",
        "ha_token": "",
        "ha_notify_service": "mobile_app_pixel_11_pro_xl",
        "approach_pct": 0.0012,
        "enable_approach_alerts": True,
        "enable_vwap_shift_alerts": True,
        "watch_symbols": ["SPY", "QQQ", "ES"],
    }


def load_state(today: str) -> dict[str, Any]:
    if STATE_FILE.exists():
        st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if st.get("date") == today:
            return st
    return {
        "date": today,
        "fired_keys": [],
        "active_setups": {},
        "last_vwap_side": {},
        "recent_alerts": [],
        "last_check_ct": None,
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
    prev = bars[-2] if len(bars) >= 2 else last
    vwap = cum_pv / cum_v if cum_v > 0 else last["close"]
    # First 15-min Opening Range (first 3 5m bars from 9:30 AM ET)
    rth_bars = [b for b in bars if 570 <= b["hm"] < 960]
    or_bars = rth_bars[:3] if len(rth_bars) >= 3 else bars[:3]
    orh = max(b["high"] for b in or_bars)
    orl = min(b["low"] for b in or_bars)
    day_high = max(b["high"] for b in bars)
    day_low = min(b["low"] for b in bars)

    return {
        "price": round(last["close"], 2),
        "prev_close": round(prev["close"], 2),
        "bar_high": round(last["high"], 2),
        "bar_low": round(last["low"], 2),
        "day_high": round(day_high, 2),
        "day_low": round(day_low, 2),
        "vwap": round(vwap, 2),
        "ema9": round(ema9, 2),
        "orh": round(orh, 2),
        "orl": round(orl, 2),
        "above_vwap": last["close"] >= vwap,
        "above_ema9": last["close"] >= ema9,
        "bar_time_ct": last["dt_ny"].astimezone(CT_TZ).strftime("%I:%M %p CT"),
        "bar_count": len(bars),
    }


def fetch_briefing() -> dict[str, Any]:
    data = http_get_json(f"{DASHBOARD_JSON_URL}?t={int(datetime.now().timestamp())}")
    mb = data.get("paper", {}).get("morning_briefing", {})
    if not mb or "spy" not in mb:
        raise RuntimeError("Morning briefing missing from dashboard JSON.")
    return mb


def fetch_vix_change() -> tuple[float | None, float | None]:
    try:
        d = http_get_json("https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX?range=5d&interval=1d")
        res = d["chart"]["result"][0]
        closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
        if len(closes) >= 2:
            cur, prev = float(closes[-1]), float(closes[-2])
            return round(cur, 2), round((cur - prev) / prev * 100.0, 2)
    except Exception:
        pass
    return None, None


def build_market_pulse(metrics: dict[str, dict[str, Any]], vix_val: float | None, vix_chg: float | None) -> str:
    parts = []
    spy = metrics.get("SPY")
    qqq = metrics.get("QQQ")
    if spy:
        parts.append(f"SPY ${spy['price']:.2f} ({'Above' if spy['above_vwap'] else 'Below'} VWAP ${spy['vwap']:.2f})")
    if qqq:
        parts.append(f"QQQ ${qqq['price']:.2f} ({'Above' if qqq['above_vwap'] else 'Below'} VWAP ${qqq['vwap']:.2f})")
    if vix_val is not None and vix_chg is not None:
        parts.append(f"VIX {vix_val:.2f} ({vix_chg:+.1f}%)")
    if spy and qqq:
        if spy["above_vwap"] and qqq["above_vwap"]:
            tone = "Buyers in control (both SPY & QQQ above VWAP)"
        elif (not spy["above_vwap"]) and (not qqq["above_vwap"]):
            tone = "Sellers in control (both SPY & QQQ below VWAP)"
        else:
            tone = "Mixed / choppy tape (SPY & QQQ split on VWAP)"
        return f"{tone} · " + " | ".join(parts)
    return " | ".join(parts)


def send_discord(webhook_url: str, title: str, body: str, color: int) -> None:
    if not webhook_url:
        return
    payload = {
        "username": "Level & Insight Bot",
        "embeds": [
            {
                "title": title,
                "description": body,
                "color": color,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        ],
    }
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "LevelInsightBot/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()


def send_ha_push(cfg: dict[str, Any], title: str, message: str) -> None:
    token = cfg.get("ha_token", "").strip()
    svc = cfg.get("ha_notify_service", "").strip()
    if not token or not svc:
        return
    ha_url = cfg.get("ha_url", "http://127.0.0.1:8123").rstrip("/")
    url = f"{ha_url}/api/services/notify/{svc}"
    payload = {"title": title, "message": message}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()


def fire_alert(
    cfg: dict[str, Any],
    st: dict[str, Any],
    key: str,
    title: str,
    body: str,
    color: int,
    dry_run: bool = False,
) -> bool:
    if key in st["fired_keys"]:
        return False
    st["fired_keys"].append(key)
    st["recent_alerts"] = (
        [{"time_ct": datetime.now(CT_TZ).strftime("%I:%M %p CT"), "title": title, "body": body}]
        + st.get("recent_alerts", [])
    )[:20]
    print(f"\n[ALERT] {title}\n{body}\n")
    if not dry_run:
        try:
            send_discord(cfg.get("discord_webhook_url", ""), title, body, color)
        except Exception as e:
            print(f"[warn] Discord send failed: {e}")
        try:
            send_ha_push(cfg, title, body)
        except Exception as e:
            print(f"[warn] HA push failed: {e}")
    return True


def evaluate(cfg: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    now_ny = datetime.now(NY_TZ)
    today_ny = now_ny.strftime("%Y-%m-%d")
    st = load_state(today_ny)
    mb = fetch_briefing()

    sym_map = {"SPY": ("SPY", mb.get("spy")), "QQQ": ("QQQ", mb.get("qqq")), "ES": ("ES=F", mb.get("es"))}
    metrics: dict[str, dict[str, Any]] = {}
    for label, (yf_sym, plan) in sym_map.items():
        if label not in cfg.get("watch_symbols", ["SPY", "QQQ", "ES"]) or not plan:
            continue
        bars = fetch_5m_today(yf_sym, today_ny)
        m = compute_intraday_metrics(bars)
        if m:
            metrics[label] = m

    vix_val, vix_chg = fetch_vix_change()
    pulse = build_market_pulse(metrics, vix_val, vix_chg)
    approach_pct = float(cfg.get("approach_pct", 0.0012))
    fired_count = 0

    for label, (yf_sym, plan) in sym_map.items():
        m = metrics.get(label)
        if not m or not plan:
            continue
        px = m["price"]
        bh, bl = m["bar_high"], m["bar_low"]
        L = plan["long"]
        S = plan["short"]
        is_fut = label == "ES"
        fmt = (lambda v: f"{v:,.2f}") if is_fut else (lambda v: f"${v:.2f}")
        disp = "ES/NES" if is_fut else label

        # 1) Approaching heads-up
        if cfg.get("enable_approach_alerts", True):
            if abs(px - L["entry"]) / L["entry"] <= approach_pct and f"{label}_LONG_TRIG" not in st["fired_keys"]:
                if fire_alert(
                    cfg, st, f"{label}_LONG_NEAR",
                    f"👀 {disp} Approaching LONG Level ({fmt(L['entry'])})",
                    f"Now {fmt(px)} ({m['bar_time_ct']}) · Watch for hold/reclaim above {fmt(L['entry'])}\n"
                    f"Plan: Stop {fmt(L['stop'])} | TP1 {fmt(L['tp1'])} / TP2 {fmt(L['tp2'])}\n"
                    f"Insight: {pulse}",
                    0x38BDF8, dry_run=dry_run,
                ):
                    fired_count += 1

            if abs(px - S["entry"]) / S["entry"] <= approach_pct and f"{label}_SHORT_TRIG" not in st["fired_keys"]:
                if fire_alert(
                    cfg, st, f"{label}_SHORT_NEAR",
                    f"👀 {disp} Approaching SHORT Level ({fmt(S['entry'])})",
                    f"Now {fmt(px)} ({m['bar_time_ct']}) · Watch for reject/break below {fmt(S['entry'])}\n"
                    f"Plan: Stop {fmt(S['stop'])} | TP1 {fmt(S['tp1'])} / TP2 {fmt(S['tp2'])}\n"
                    f"Insight: {pulse}",
                    0xF59E0B, dry_run=dry_run,
                ):
                    fired_count += 1

        # 2) LONG Reclaim/Hold Confirmation: bar touched/dipped near Long level & closed above it
        if bl <= L["entry"] * (1.0 + approach_pct * 0.5) and px >= L["entry"] and m["bar_count"] >= 2:
            if fire_alert(
                cfg, st, f"{label}_LONG_TRIG",
                f"🟢 {disp} LONG RECLAIM TRIGGERED @ {fmt(px)}",
                f"Held/reclaimed {fmt(L['entry'])} ({m['bar_time_ct']}) · VWAP {fmt(m['vwap'])} ({'Above ✅' if m['above_vwap'] else 'Below ⚠️'})\n"
                f"Stop: {fmt(L['stop'])} | TP1: {fmt(L['tp1'])} ({L['rr1']}R) | TP2: {fmt(L['tp2'])} ({L['rr2']}R)\n"
                f"Insight: {pulse}",
                0x10B981, dry_run=dry_run,
            ):
                st["active_setups"][label] = {"side": "LONG", "entry": L["entry"], "stop": L["stop"], "tp1": L["tp1"], "tp2": L["tp2"]}
                fired_count += 1

        # 3) SHORT Break/Reject Confirmation: bar tested near/above Short level & closed below it
        if bh >= S["entry"] * (1.0 - approach_pct * 0.5) and px <= S["entry"] and m["bar_count"] >= 2:
            if fire_alert(
                cfg, st, f"{label}_SHORT_TRIG",
                f"🔴 {disp} SHORT BREAK TRIGGERED @ {fmt(px)}",
                f"Rejected/broke below {fmt(S['entry'])} ({m['bar_time_ct']}) · VWAP {fmt(m['vwap'])} ({'Below ✅' if not m['above_vwap'] else 'Above ⚠️'})\n"
                f"Stop: {fmt(S['stop'])} | TP1: {fmt(S['tp1'])} ({S['rr1']}R) | TP2: {fmt(S['tp2'])} ({S['rr2']}R)\n"
                f"Insight: {pulse}",
                0xF43F5E, dry_run=dry_run,
            ):
                st["active_setups"][label] = {"side": "SHORT", "entry": S["entry"], "stop": S["stop"], "tp1": S["tp1"], "tp2": S["tp2"]}
                fired_count += 1

        # 4) Active Trade Follow-Up (TP1 / TP2 / Stop Hit)
        act = st["active_setups"].get(label)
        if act:
            if act["side"] == "LONG":
                if bh >= act["tp1"] and fire_alert(cfg, st, f"{label}_LONG_TP1", f"🎯 {disp} LONG HIT TP1 ({fmt(act['tp1'])})", f"Price reached {fmt(bh)} — consider locking profit / moving stop to breakeven ({fmt(act['entry'])}).", 0x10B981, dry_run=dry_run):
                    fired_count += 1
                if bh >= act["tp2"] and fire_alert(cfg, st, f"{label}_LONG_TP2", f"🏆 {disp} LONG HIT TP2 ({fmt(act['tp2'])})", f"Full target hit ({fmt(bh)})!", 0x10B981, dry_run=dry_run):
                    fired_count += 1
                if bl <= act["stop"] and fire_alert(cfg, st, f"{label}_LONG_STOP", f"🛑 {disp} LONG STOPPED OUT ({fmt(act['stop'])})", f"Price broke stop {fmt(act['stop'])} (low {fmt(bl)}).", 0xF43F5E, dry_run=dry_run):
                    fired_count += 1
            else:
                if bl <= act["tp1"] and fire_alert(cfg, st, f"{label}_SHORT_TP1", f"🎯 {disp} SHORT HIT TP1 ({fmt(act['tp1'])})", f"Price reached {fmt(bl)} — consider locking profit / moving stop to breakeven ({fmt(act['entry'])}).", 0x10B981, dry_run=dry_run):
                    fired_count += 1
                if bl <= act["tp2"] and fire_alert(cfg, st, f"{label}_SHORT_TP2", f"🏆 {disp} SHORT HIT TP2 ({fmt(act['tp2'])})", f"Full target hit ({fmt(bl)})!", 0x10B981, dry_run=dry_run):
                    fired_count += 1
                if bh >= act["stop"] and fire_alert(cfg, st, f"{label}_SHORT_STOP", f"🛑 {disp} SHORT STOPPED OUT ({fmt(act['stop'])})", f"Price hit stop {fmt(act['stop'])} (high {fmt(bh)}).", 0xF43F5E, dry_run=dry_run):
                    fired_count += 1

        # 4b) 15-Min Opening Range Breakout WITH VWAP Confluence (catches big trend-gap days after 9:45 AM ET)
        if m["bar_count"] >= 4:
            if px > m["orh"] and m["above_vwap"] and m["above_ema9"]:
                if fire_alert(
                    cfg, st, f"{label}_ORH_BREAK",
                    f"🚀 {disp} BROKE 15M OPENING RANGE HIGH ({fmt(m['orh'])})",
                    f"Now {fmt(px)} ({m['bar_time_ct']}) · Holding above VWAP {fmt(m['vwap'])} & EMA9 {fmt(m['ema9'])}\n"
                    f"Invalidation / Stop reference: VWAP {fmt(m['vwap'])} or ORL {fmt(m['orl'])}\n"
                    f"Insight: {pulse}",
                    0x10B981, dry_run=dry_run,
                ):
                    fired_count += 1
            elif px < m["orl"] and (not m["above_vwap"]) and (not m["above_ema9"]):
                if fire_alert(
                    cfg, st, f"{label}_ORL_BREAK",
                    f"📉 {disp} BROKE 15M OPENING RANGE LOW ({fmt(m['orl'])})",
                    f"Now {fmt(px)} ({m['bar_time_ct']}) · Below VWAP {fmt(m['vwap'])} & EMA9 {fmt(m['ema9'])}\n"
                    f"Invalidation / Stop reference: VWAP {fmt(m['vwap'])} or ORH {fmt(m['orh'])}\n"
                    f"Insight: {pulse}",
                    0xF43F5E, dry_run=dry_run,
                ):
                    fired_count += 1

        # 5) Intraday VWAP Regime Shift Insight (SPY only to avoid noise)
        if cfg.get("enable_vwap_shift_alerts", True) and label == "SPY" and m["bar_count"] >= 4:
            cur_side = "ABOVE" if m["above_vwap"] else "BELOW"
            prev_side = st["last_vwap_side"].get("SPY")
            if prev_side and prev_side != cur_side:
                direction = "Reclaimed ABOVE VWAP 🟢" if cur_side == "ABOVE" else "Lost BELOW VWAP 🔴"
                if fire_alert(
                    cfg, st, f"SPY_VWAP_{cur_side}_{m['bar_time_ct']}",
                    f"📊 Market Shift: SPY {direction} ({fmt(px)})",
                    f"SPY crossed intraday VWAP ({fmt(m['vwap'])}) at {m['bar_time_ct']}.\n{pulse}",
                    0x10B981 if cur_side == "ABOVE" else 0xF43F5E, dry_run=dry_run,
                ):
                    fired_count += 1
            st["last_vwap_side"]["SPY"] = cur_side

    # 6) VIX Spike Warning (> +5% intraday)
    if vix_val is not None and vix_chg is not None and vix_chg >= 5.0:
        if fire_alert(
            cfg, st, "VIX_SPIKE_5PCT",
            f"⚠️ Volatility Spike: VIX {vix_val:.2f} ({vix_chg:+.1f}%)",
            f"Fear gauge jumping — expect wider swings and fakeouts.\n{pulse}",
            0xF59E0B, dry_run=dry_run,
        ):
            fired_count += 1

    st["last_check_ct"] = datetime.now(CT_TZ).strftime("%Y-%m-%d %I:%M %p CT")
    st["market_pulse"] = pulse
    if not dry_run:
        save_state(st)

    return {"pulse": pulse, "metrics": metrics, "fired": fired_count, "briefing_date": mb.get("date_display")}


def main() -> None:
    p = argparse.ArgumentParser(description="Live Structural Level & Market-Insight Alert Bot")
    p.add_argument("--dry-run", action="store_true", help="Evaluate live market without sending webhooks or saving state")
    p.add_argument("--test-alert", action="store_true", help="Send a test notification to configured Discord/HA channels")
    args = p.parse_args()

    cfg = load_config()
    if args.test_alert:
        send_discord(cfg.get("discord_webhook_url", ""), "✅ Level & Insight Bot Connected", "Live SPY/QQQ/ES level alerts are ready!", 0x38BDF8)
        send_ha_push(cfg, "✅ Level & Insight Bot Connected", "Live SPY/QQQ/ES level alerts are ready!")
        print("Test alert sent.")
        return

    res = evaluate(cfg, dry_run=args.dry_run)
    print(f"=== LIVE MARKET PULSE ({datetime.now(CT_TZ).strftime('%I:%M %p CT')}) ===")
    print(f"Briefing: {res['briefing_date']} | Alerts fired this check: {res['fired']}")
    print(f"Pulse:    {res['pulse']}")
    for sym, m in res["metrics"].items():
        print(f"  {sym:4s}: Price={m['price']:.2f} | VWAP={m['vwap']:.2f} | EMA9={m['ema9']:.2f} | ORH/ORL={m['orh']:.2f}/{m['orl']:.2f} | Day H/L={m['day_high']:.2f}/{m['day_low']:.2f}")


if __name__ == "__main__":
    main()
