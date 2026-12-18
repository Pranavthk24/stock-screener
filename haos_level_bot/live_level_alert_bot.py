#!/usr/bin/env python3
"""
100% Native HAOS Live Structural Level, Market-Insight & Scorecard Bot (SPY, QQQ, ES/MES/NES).

Zero external dependencies, zero API keys, zero tokens needed!
Works seamlessly BOTH on the 2-minute weekday schedule AND on manual 1-tap Refresh anytime
(pre-market, intraday, or after-hours):
  - Fetches today's Morning Briefing from GitHub Pages; if not yet updated for today,
    automatically calculates today's exact 15-day OHLC structural levels locally on the fly!
  - Uses live 5m RTH bars during market hours (VWAP, EMA9, 15m ORH/ORL, alerts, scorecard),
    and falls back cleanly to live Pre-Market / Extended-Hours quotes when run manually
    outside 8:30 AM - 3:00 PM CT!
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
    "date", "trigger_time_ct", "ticker", "signal_type", "side",
    "entry_px", "stop_px", "tp1_px", "tp2_px", "exit_px",
    "outcome", "pnl_pts", "pnl_pct", "r_mult", "mfe_pts", "mae_pts",
    "vwap_aligned", "vix_at_trigger",
]


def round_tick(px: float, tick: float = 0.01) -> float:
    return round(round(px / tick) * tick, 2)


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
    rows = list(csv.DictReader(SCORECARD_CSV.open("r", newline="", encoding="utf-8")))
    if not rows:
        return {"total": 0, "wins": 0, "win_rate": 0.0, "avg_r": 0.0, "by_type": {}}
    total = len(rows)
    wins = sum(1 for r in rows if float(r.get("pnl_pts", 0)) > 0)
    avg_r = sum(float(r.get("r_mult", 0)) for r in rows) / total
    by_type: dict[str, dict[str, Any]] = {}
    for r in rows:
        st_t = r.get("signal_type", "UNKNOWN")
        b = by_type.setdefault(st_t, {"n": 0, "w": 0, "sum_r": 0.0})
        b["n"] += 1
        if float(r.get("pnl_pts", 0)) > 0:
            b["w"] += 1
        b["sum_r"] += float(r.get("r_mult", 0))
    return {
        "total": total,
        "wins": wins,
        "win_rate": round(wins / total * 100.0, 1),
        "avg_r": round(avg_r, 2),
        "by_type": {
            k: {"trades": v["n"], "win_pct": round(v["w"] / v["n"] * 100.0, 1), "avg_r": round(v["sum_r"] / v["n"], 2)}
            for k, v in by_type.items()
        },
    }


def finalize_tracked_signals(st: dict[str, Any], dry_run: bool = False) -> None:
    for tr in list(st.get("tracked_signals", {}).values()):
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
            "pnl_pct": round(pnl_pts / entry * 100.0, 3),
            "r_mult": round(pnl_pts / risk, 2),
            "mfe_pts": round(float(tr.get("mfe_pts", 0.0)), 2),
            "mae_pts": round(float(tr.get("mae_pts", 0.0)), 2),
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


def fetch_bars(sym: str, rng: str, interval: str, prepost: bool = True) -> list[dict[str, Any]]:
    pp = "true" if prepost else "false"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval={interval}&includePrePost={pp}"
    res = http_get_json(url)["chart"]["result"][0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(ts):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        v = q["volume"][i] or 0
        if None in (o, h, l, c):
            continue
        dt_ny = datetime.fromtimestamp(t, tz=NY_TZ)
        bars.append({
            "dt_ny": dt_ny,
            "date": dt_ny.strftime("%Y-%m-%d"),
            "hm": dt_ny.hour * 60 + dt_ny.minute,
            "open": float(o), "high": float(h), "low": float(l), "close": float(c),
            "volume": float(v),
        })
    return bars


def build_local_etf_plan(sym: str, today_ny: str) -> dict[str, Any]:
    daily = fetch_bars(sym, "3mo", "1d", prepost=False)
    intra = fetch_bars(sym, "5d", "15m", prepost=True)
    hist = [b for b in daily if b["date"] < today_ny]
    if len(hist) < 20:
        hist = daily[:-1]
    prev, prev2 = hist[-1], hist[-2]
    ladder = sorted({round_tick(b[k]) for b in hist[-15:] for k in ("high", "low", "close")})
    pdo, pdh, pdl, pdc = round_tick(prev["open"]), round_tick(prev["high"]), round_tick(prev["low"]), round_tick(prev["close"])
    rng = max(pdh - pdl, pdc * 0.004)
    on_bars = [b for b in intra if (b["date"] == prev["date"] and b["hm"] >= 960) or (b["date"] == today_ny and b["hm"] < 570)]
    on_last = round_tick(on_bars[-1]["close"]) if on_bars else pdc
    stop_dist = round_tick(max(pdc * 0.0009, min(pdc * 0.0021, 0.105 * rng)))

    def nxt_up(ref: float, md: float) -> float | None:
        c = [x for x in ladder if x >= ref + md]
        return c[0] if c else None

    def nxt_dn(ref: float, md: float) -> float | None:
        c = [x for x in ladder if x <= ref - md]
        return c[-1] if c else None

    if on_last > pdh + stop_dist:
        le, ls = pdh, round_tick(pdh - stop_dist)
        res = nxt_up(on_last, stop_dist) or round_tick(on_last + 2.5 * stop_dist)
        lt1 = round_tick((le + res) / 2.0) if (res - le) >= stop_dist * 4.0 else res
        lt2 = res if lt1 < res else (nxt_up(res, stop_dist * 1.2) or round_tick(res + 2.0 * stop_dist))
        se = round_tick(res - min(0.80, stop_dist * 0.55))
        ss = round_tick(se + stop_dist)
        st1 = round_tick((se + pdh) / 2.0) if (se - pdh) >= stop_dist * 4.0 else pdh
        st2 = pdh
    elif on_last < pdl - stop_dist:
        sup = nxt_dn(on_last, stop_dist) or round_tick(on_last - 2.5 * stop_dist)
        se, ss = pdl, round_tick(pdl + stop_dist)
        st1 = round_tick((se + sup) / 2.0) if (se - sup) >= stop_dist * 4.0 else sup
        st2 = sup
        le = round_tick(sup + min(0.80, stop_dist * 0.55))
        ls = round_tick(le - stop_dist)
        lt1 = round_tick((le + pdl) / 2.0) if (pdl - le) >= stop_dist * 4.0 else pdl
        lt2 = pdl
    else:
        bt, bb = max(pdo, pdc), min(pdo, pdc)
        if (bt - bb) < pdc * 0.0015:
            bt, bb = round_tick(pdc + 0.15 * rng), round_tick(pdc - 0.15 * rng)
        le, se = round_tick(bt), round_tick(bb)
        ls, ss = round_tick(le - stop_dist), round_tick(se + stop_dist)
        if (pdh - le) >= stop_dist * 2.4:
            lt1, lt2 = round_tick((le + pdh) / 2.0), pdh
        else:
            lt1 = pdh if (pdh - le) >= stop_dist * 1.2 else (nxt_up(le, stop_dist * 1.4) or round_tick(le + 1.8 * stop_dist))
            lt2 = nxt_up(lt1, stop_dist * 1.5) or round_tick(lt1 + 2.2 * stop_dist)
        if (se - pdl) >= stop_dist * 2.4:
            st1 = round_tick(prev2["close"]) if pdl + 0.5 * stop_dist < prev2["close"] < se - 1.2 * stop_dist else round_tick((se + pdl) / 2.0)
            st2 = pdl
        else:
            st1 = pdl if (se - pdl) >= stop_dist * 1.2 else (nxt_dn(se, stop_dist * 1.4) or round_tick(se - 1.8 * stop_dist))
            st2 = nxt_dn(st1, stop_dist * 1.5) or round_tick(st1 - 2.2 * stop_dist)

    return {
        "long": {"entry": le, "stop": ls, "tp1": lt1, "tp2": lt2, "rr1": round((lt1 - le) / max(le - ls, 0.01), 1), "rr2": round((lt2 - le) / max(le - ls, 0.01), 1)},
        "short": {"entry": se, "stop": ss, "tp1": st1, "tp2": st2, "rr1": round((se - st1) / max(ss - se, 0.01), 1), "rr2": round((se - st2) / max(ss - se, 0.01), 1)},
    }


def build_local_es_plan(today_ny: str) -> dict[str, Any]:
    daily = fetch_bars("ES=F", "3mo", "1d", prepost=False)
    intra = fetch_bars("ES=F", "5d", "15m", prepost=True)
    hist = [b for b in daily if b["date"] < today_ny]
    if len(hist) < 20:
        hist = daily[:-1]
    prev = hist[-1]
    pdo, pdh, pdl, pdc = prev["open"], prev["high"], prev["low"], prev["close"]
    rng = max(pdh - pdl, 25.0)
    pp = (pdh + pdl + pdc) / 3.0
    on_bars = [b for b in intra if (b["date"] == prev["date"] and b["hm"] >= 1080) or (b["date"] == today_ny and b["hm"] < 570)]
    gopen = round_tick(on_bars[0]["open"], 0.5) if on_bars else round_tick(pdc, 0.5)
    on_h = round_tick(max(b["high"] for b in on_bars), 0.5) if on_bars else round_tick(pdh, 0.5)
    on_l = round_tick(min(b["low"] for b in on_bars), 0.5) if on_bars else round_tick(pdl, 0.5)
    anchor = gopen if abs(gopen - pdc) >= 4.0 else round_tick(pp, 0.5)
    lr = round_tick(max(4.0, min(10.0, 0.07 * rng)), 0.5)
    sr = round_tick(max(5.0, min(12.0, 0.09 * rng)), 0.5)
    le, ls = anchor, round_tick(anchor - lr, 0.5)
    ups = sorted({round_tick(x, 0.5) for x in [pdc, on_h, pdh, le + 2.0 * lr] if x >= le + 1.5 * lr})
    lt1, lt2 = ups[0], (ups[1] if len(ups) > 1 else round_tick(ups[0] + 1.5 * lr, 0.5))
    se, ss = round_tick(anchor - 1.5, 0.5), round_tick(anchor - 1.5 + sr, 0.5)
    dns = sorted({round_tick(x, 0.5) for x in [on_l, pdl, pdo, se - 2.0 * sr] if x <= se - 1.5 * sr}, reverse=True)
    st1, st2 = dns[0], (dns[1] if len(dns) > 1 else round_tick(dns[0] - 1.5 * sr, 0.5))
    return {
        "long": {"entry": le, "stop": ls, "tp1": lt1, "tp2": lt2, "rr1": round((lt1 - le) / max(le - ls, 0.5), 1), "rr2": round((lt2 - le) / max(le - ls, 0.5), 1)},
        "short": {"entry": se, "stop": ss, "tp1": st1, "tp2": st2, "rr1": round((se - st1) / max(ss - se, 0.5), 1), "rr2": round((se - st2) / max(ss - se, 0.5), 1)},
    }


def fetch_briefing(today_ny: str) -> dict[str, Any]:
    expected_disp = datetime.strptime(today_ny, "%Y-%m-%d").strftime("%b %d, %Y").upper()
    try:
        data = http_get_json(f"{DASHBOARD_JSON_URL}?t={int(datetime.now().timestamp())}")
        mb = data.get("paper", {}).get("morning_briefing", {})
        if mb and mb.get("date_display") == expected_disp and "spy" in mb:
            return mb
    except Exception:
        pass
    # Fresh local fallback if GitHub Actions morning briefing hasn't posted today yet!
    return {
        "date_display": expected_disp,
        "spy": build_local_etf_plan("SPY", today_ny),
        "qqq": build_local_etf_plan("QQQ", today_ny),
        "es": build_local_es_plan(today_ny),
    }


def compute_intraday_metrics(sym: str, today_ny: str) -> dict[str, Any] | None:
    all_bars = fetch_bars(sym, "5d", "5m", prepost=True)
    today_bars = [b for b in all_bars if b["date"] == today_ny]
    rth_bars = [b for b in today_bars if 570 <= b["hm"] < 960]

    # Use RTH bars once market is open; fall back to live pre-market/overnight quotes before 9:30 AM ET!
    if rth_bars:
        bars = rth_bars
        session = "RTH"
    elif today_bars:
        bars = today_bars
        session = "PRE"
    elif all_bars:
        bars = all_bars[-12:]
        session = "AFTER"
    else:
        return None

    # Winsorize outlier volume spikes (>10x median bar volume) to prevent Yahoo dark-pool/block-print glitches from corrupting VWAP
    nz_vols = sorted(b["volume"] for b in bars if b["volume"] > 0)
    vol_cap = (nz_vols[len(nz_vols) // 2] * 10.0) if len(nz_vols) >= 5 else float("inf")

    cum_pv = cum_v = 0.0
    prev_cum_pv = prev_cum_v = 0.0
    ema9 = bars[0]["close"]
    for idx, b in enumerate(bars):
        tp = (b["high"] + b["low"] + b["close"]) / 3.0
        vol = min(max(b["volume"], 1.0), vol_cap)
        cum_pv += tp * vol
        cum_v += vol
        if idx == len(bars) - 2:
            prev_cum_pv, prev_cum_v = cum_pv, cum_v
        ema9 = 0.2 * b["close"] + 0.8 * ema9

    last = bars[-1]
    prev_closed = bars[-2] if len(bars) >= 2 else last
    vwap = cum_pv / cum_v if cum_v > 0 else last["close"]
    closed_vwap = prev_cum_pv / prev_cum_v if prev_cum_v > 0 else vwap
    or_bars = rth_bars[:3] if len(rth_bars) >= 3 else []

    return {
        "session": session,
        "price": round(last["close"], 2),
        "closed_price": round(prev_closed["close"], 2),
        "closed_vwap": round(closed_vwap, 2),
        "bar_high": round(last["high"], 2),
        "bar_low": round(last["low"], 2),
        "day_high": round(max(b["high"] for b in bars), 2),
        "day_low": round(min(b["low"] for b in bars), 2),
        "vwap": round(vwap, 2),
        "ema9": round(ema9, 2),
        "orh": round(max(b["high"] for b in or_bars), 2) if or_bars else None,
        "orl": round(min(b["low"] for b in or_bars), 2) if or_bars else None,
        "above_vwap": last["close"] >= vwap,
        "above_ema9": last["close"] >= ema9,
        "bar_time_ct": last["dt_ny"].astimezone(CT_TZ).strftime("%I:%M %p"),
        "bar_count": len(rth_bars),
    }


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
    if spy and spy["session"] != "RTH":
        tone = "Pre-Market (Waiting for 8:30 AM CT open)" if spy["session"] == "PRE" else "After-Hours / Closed"
    elif spy and qqq:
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
        lbl = "Pre" if spy["session"] == "PRE" else "VWAP"
        parts.append(f"SPY ${spy['price']:.2f} ({lbl} ${spy['vwap']:.2f})")
    if qqq:
        parts.append(f"QQQ ${qqq['price']:.2f}")
    if metrics.get("ES"):
        parts.append(f"ES {metrics['ES']['price']:,.2f}")
    if vix_val is not None and vix_chg is not None:
        parts.append(f"VIX {vix_val:.2f} ({vix_chg:+.1f}%)")
    return tone, " | ".join(parts)


def register_tracked_signal(st, sig_key, date_str, time_ct, ticker, signal_type, side, entry_px, stop_px, tp1_px, tp2_px, vwap_aligned, vix_val) -> None:
    if sig_key in st["tracked_signals"]:
        return
    st["tracked_signals"][sig_key] = {
        "date": date_str, "trigger_time_ct": time_ct, "ticker": ticker, "signal_type": signal_type,
        "side": side, "entry_px": round(entry_px, 2), "stop_px": round(stop_px, 2),
        "tp1_px": round(tp1_px, 2), "tp2_px": round(tp2_px, 2), "last_px": round(entry_px, 2),
        "exit_px": None, "outcome": "OPEN", "mfe_pts": 0.0, "mae_pts": 0.0,
        "vwap_aligned": vwap_aligned, "vix_at_trigger": vix_val if vix_val is not None else "", "logged": False,
    }


def update_tracked_signals(st: dict[str, Any], metrics: dict[str, dict[str, Any]]) -> None:
    for tr in st.get("tracked_signals", {}).values():
        if tr.get("logged"):
            continue
        m = metrics.get(tr["ticker"])
        if not m or m["session"] != "RTH":
            continue
        tr["last_px"] = m["price"]
        entry, stop, tp1, tp2 = float(tr["entry_px"]), float(tr["stop_px"]), float(tr["tp1_px"]), float(tr["tp2_px"])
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
    mb = fetch_briefing(today_ny)

    sym_map = {"SPY": ("SPY", mb.get("spy")), "QQQ": ("QQQ", mb.get("qqq")), "ES": ("ES=F", mb.get("es"))}
    metrics: dict[str, dict[str, Any]] = {}
    for label, (yf_sym, _plan) in sym_map.items():
        try:
            m = compute_intraday_metrics(yf_sym, today_ny)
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
        item = {"time": time_ct_str, "title": title, "message": message, "priority": priority, "tag": key.lower(), "url": DASHBOARD_PAGE_URL}
        new_alerts.append(item)
        st["recent_alerts"] = ([item] + st.get("recent_alerts", []))[:15]
        return True

    update_tracked_signals(st, metrics)

    # Only fire trade alerts during live RTH session (never false pre-market spam!)
    for label, (_yf_sym, plan) in sym_map.items():
        m = metrics.get(label)
        if not m or not plan or m["session"] != "RTH":
            continue
        px, bh, bl = m["price"], m["bar_high"], m["bar_low"]
        L, S = plan["long"], plan["short"]
        is_fut = label == "ES"
        fmt = (lambda v: f"{v:,.2f}") if is_fut else (lambda v: f"${v:.2f}")
        disp = "ES/NES" if is_fut else label

        if abs(px - L["entry"]) / L["entry"] <= APPROACH_PCT and f"{label}_LONG_TRIG" not in st["fired_keys"]:
            emit(f"{label}_LONG_NEAR", f"👀 {disp} Near LONG {fmt(L['entry'])}", f"Now {fmt(px)} · Watch hold/reclaim. Stop {fmt(L['stop'])} | TP1 {fmt(L['tp1'])}. {tone}", "normal")
        if abs(px - S["entry"]) / S["entry"] <= APPROACH_PCT and f"{label}_SHORT_TRIG" not in st["fired_keys"]:
            emit(f"{label}_SHORT_NEAR", f"👀 {disp} Near SHORT {fmt(S['entry'])}", f"Now {fmt(px)} · Watch reject/break. Stop {fmt(S['stop'])} | TP1 {fmt(S['tp1'])}. {tone}", "normal")

        if bl <= L["entry"] * (1.0 + APPROACH_PCT * 0.5) and px >= L["entry"] and m["bar_count"] >= 2:
            if emit(f"{label}_LONG_TRIG", f"🟢 {disp} LONG RECLAIM @ {fmt(px)}", f"Held {fmt(L['entry'])} | Stop {fmt(L['stop'])} | TP1 {fmt(L['tp1'])} / TP2 {fmt(L['tp2'])}. {tone}", "high"):
                st["active_setups"][label] = {"side": "LONG", "entry": L["entry"], "stop": L["stop"], "tp1": L["tp1"], "tp2": L["tp2"]}
                register_tracked_signal(st, f"{label}_LONG_TRIG", today_ny, time_ct_str, label, "LONG_RECLAIM", "LONG", px, L["stop"], L["tp1"], L["tp2"], m["above_vwap"], vix_val)

        if bh >= S["entry"] * (1.0 - APPROACH_PCT * 0.5) and px <= S["entry"] and m["bar_count"] >= 2:
            if emit(f"{label}_SHORT_TRIG", f"🔴 {disp} SHORT BREAK @ {fmt(px)}", f"Rejected {fmt(S['entry'])} | Stop {fmt(S['stop'])} | TP1 {fmt(S['tp1'])} / TP2 {fmt(S['tp2'])}. {tone}", "high"):
                st["active_setups"][label] = {"side": "SHORT", "entry": S["entry"], "stop": S["stop"], "tp1": S["tp1"], "tp2": S["tp2"]}
                register_tracked_signal(st, f"{label}_SHORT_TRIG", today_ny, time_ct_str, label, "SHORT_BREAK", "SHORT", px, S["stop"], S["tp1"], S["tp2"], not m["above_vwap"], vix_val)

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

        if m["bar_count"] >= 4 and m["orh"] is not None and m["orl"] is not None:
            or_rng = max(m["orh"] - m["orl"], px * 0.002)
            if px > m["orh"] and m["above_vwap"] and m["above_ema9"]:
                if emit(f"{label}_ORH_BREAK", f"🚀 {disp} Broke 15m High ({fmt(m['orh'])})", f"Now {fmt(px)} above VWAP {fmt(m['vwap'])}. Stop ref: VWAP/ORL {fmt(m['orl'])}. {tone}", "high"):
                    stop_ref = min(m["vwap"], m["orh"] - 0.5 * or_rng)
                    risk = max(px - stop_ref, 0.5 if is_fut else 0.30)
                    register_tracked_signal(st, f"{label}_ORH_BREAK", today_ny, time_ct_str, label, "ORH_BREAK", "LONG", px, stop_ref, px + 1.5 * risk, px + 2.5 * risk, True, vix_val)
            elif px < m["orl"] and (not m["above_vwap"]) and (not m["above_ema9"]):
                if emit(f"{label}_ORL_BREAK", f"📉 {disp} Broke 15m Low ({fmt(m['orl'])})", f"Now {fmt(px)} below VWAP {fmt(m['vwap'])}. Stop ref: VWAP/ORH {fmt(m['orh'])}. {tone}", "high"):
                    stop_ref = max(m["vwap"], m["orl"] + 0.5 * or_rng)
                    risk = max(stop_ref - px, 0.5 if is_fut else 0.30)
                    register_tracked_signal(st, f"{label}_ORL_BREAK", today_ny, time_ct_str, label, "ORL_BREAK", "SHORT", px, stop_ref, px - 1.5 * risk, px - 2.5 * risk, True, vix_val)

        # Anti-whipsaw SPY VWAP flip: requires completed 5m candle close >= 0.08% (~$0.58) past VWAP + 30-min cooldown
        if label == "SPY" and m["bar_count"] >= 4:
            cpx, cvw = m["closed_price"], m["closed_vwap"]
            decided_side = None
            if cpx >= cvw * 1.0008:
                decided_side = "ABOVE"
            elif cpx <= cvw * 0.9992:
                decided_side = "BELOW"
            if decided_side:
                prev_side = st["last_vwap_side"].get("SPY")
                now_min = now_ny.hour * 60 + now_ny.minute
                last_alert_min = st.get("last_vwap_alert_min", -999)
                if prev_side and prev_side != decided_side and (now_min - last_alert_min) >= 30:
                    msg_dir = "Reclaimed ABOVE VWAP 🟢" if decided_side == "ABOVE" else "Lost BELOW VWAP 🔴"
                    if emit(f"SPY_VWAP_{decided_side}_{now_min}", f"📊 SPY {msg_dir} ({fmt(cpx)})", f"5m close cleared VWAP {fmt(cvw)} by >0.08%. {tone} | {detail_line}", "normal"):
                        st["last_vwap_alert_min"] = now_min
                st["last_vwap_side"]["SPY"] = decided_side

    if metrics.get("SPY", {}).get("session") == "RTH" and vix_val is not None and vix_chg is not None and vix_chg >= 5.0:
        emit("VIX_SPIKE_5PCT", f"⚠️ VIX Spike {vix_val:.2f} ({vix_chg:+.1f}%)", f"Volatility expanding — expect wider swings. {tone}", "high")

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
                "session": m["session"] if m else "PRE",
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
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--pretty", action="store_true")
    args = p.parse_args()
    out = run(dry_run=args.dry_run)
    print(json.dumps(out, indent=2) if args.pretty else json.dumps(out, separators=(",", ":")))


if __name__ == "__main__":
    main()
