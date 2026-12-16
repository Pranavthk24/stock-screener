#!/usr/bin/env python3
"""
Automated CME E-nano S&P 500 Futures (NES) Paper Trader for GitHub Actions & Dashboard.

Tracks TWO $5,000 simulated NES accounts side-by-side using live ES=F data:
  - Strategy E: Hybrid Core 200-SMA (1 NES) + IBS<0.20 Dip Booster (+1 NES)
  - Strategy C: IBS<0.20 2-Step Scale-In Ladder (1-2 NES, active swing)

Logs real-world net P&L under BOTH broker fee models:
  - Tradovate Free: $1.20 RT all-in ($0.70 fees + $0.50 slippage)
  - Robinhood Gold: $1.84 RT all-in ($1.34 fees + $0.50 slippage)
"""

from __future__ import annotations

import argparse
import csv
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "nes_state.json"
TRADES_CSV = BASE_DIR / "nes_trades.csv"
JOURNAL_CSV = BASE_DIR / "nes_daily_journal.csv"

MULTIPLIER = 0.50
TICK_SIZE = 0.50
START_CAPITAL = 5000.0
COST_TV_RT = 1.20
COST_RH_RT = 1.84
NY_TZ = ZoneInfo("America/New_York")


def round_tick(price: float) -> float:
    return round(price / TICK_SIZE) * TICK_SIZE


def fetch_es_daily(range_str: str = "2y") -> list[dict[str, Any]]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/ES=F?range={range_str}&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    res = data["chart"]["result"][0]
    ts_list = res["timestamp"]
    q = res["indicators"]["quote"][0]
    bars: list[dict[str, Any]] = []
    seen_dates: set[str] = set()
    for i, ts in enumerate(ts_list):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        dt_str = datetime.fromtimestamp(ts, tz=NY_TZ).strftime("%Y-%m-%d")
        bar = {"date": dt_str, "open": float(o), "high": float(h), "low": float(l), "close": float(c)}
        if dt_str in seen_dates:
            bars[-1] = bar
        else:
            seen_dates.add(dt_str)
            bars.append(bar)
    return bars


def compute_indicators(bars: list[dict[str, Any]]) -> dict[str, Any]:
    if len(bars) < 205:
        raise RuntimeError(f"Need >=205 daily bars, got {len(bars)}")
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]

    sma200 = sum(closes[-200:]) / 200.0
    sma5 = sum(closes[-5:]) / 5.0

    avg_g = avg_l = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g, lo = max(d, 0.0), max(-d, 0.0)
        if i == 1:
            avg_g, avg_l = g, lo
        else:
            avg_g = 0.5 * g + 0.5 * avg_g
            avg_l = 0.5 * lo + 0.5 * avg_l
    rsi2 = 100.0 if avg_l == 0 else 100.0 - (100.0 / (1.0 + avg_g / avg_l))

    atr = 0.0
    for i in range(1, len(bars)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        atr = tr if i == 1 else (tr + 13.0 * atr) / 14.0

    last = bars[-1]
    prev = bars[-2]
    rng = last["high"] - last["low"]
    ibs = (last["close"] - last["low"]) / rng if rng > 0 else 0.5

    return {
        "date": last["date"],
        "open": round_tick(last["open"]),
        "high": round_tick(last["high"]),
        "low": round_tick(last["low"]),
        "close": round_tick(last["close"]),
        "prev_high": round_tick(prev["high"]),
        "sma200": round(sma200, 2),
        "sma5": round(sma5, 2),
        "ibs": round(ibs, 4),
        "rsi2": round(rsi2, 2),
        "atr14": round(atr, 2),
        "above_200_entry": last["close"] > sma200 * 1.005,
        "below_200_exit": last["close"] < sma200 * 0.995,
        "above_200": last["close"] > sma200,
        "regime": "BULL" if last["close"] > sma200 else "BEAR",
        "reclaim_level_e": round_tick(sma200 * 1.005),
    }


def default_state() -> dict[str, Any]:
    return {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "updated_utc": datetime.now(timezone.utc).isoformat(),
        "last_run_date": None,
        "last_market": {},
        "last_actions": [],
        "strategy_e": {
            "name": "Strategy E: Hybrid Core 200-SMA + IBS Booster (1-2 NES)",
            "cash_tv": START_CAPITAL,
            "cash_rh": START_CAPITAL,
            "core_qty": 0,
            "core_entry": 0.0,
            "core_entry_date": None,
            "tac_qty": 0,
            "tac_entry": 0.0,
            "tac_entry_date": None,
            "tac_stop": None,
            "tac_days": 0,
            "closed_trades": 0,
            "wins": 0,
        },
        "strategy_c": {
            "name": "Strategy C: IBS<0.20 2-Step Scale-In Ladder (1-2 NES)",
            "cash_tv": START_CAPITAL,
            "cash_rh": START_CAPITAL,
            "qty": 0,
            "avg_entry": 0.0,
            "entry_date": None,
            "stop": None,
            "days": 0,
            "closed_trades": 0,
            "wins": 0,
        },
    }


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return default_state()


def save_state(state: dict[str, Any]) -> None:
    state["updated_utc"] = datetime.now(timezone.utc).isoformat()
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def append_csv(path: Path, row: dict[str, Any]) -> None:
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not exists:
            w.writeheader()
        w.writerow(row)


def record_trade(
    strat_key: str,
    leg: str,
    entry_date: str,
    exit_date: str,
    qty: int,
    entry_px: float,
    exit_px: float,
    reason: str,
    st: dict[str, Any],
) -> dict[str, Any]:
    gross = (exit_px - entry_px) * MULTIPLIER * qty
    net_tv = gross - COST_TV_RT * qty
    net_rh = gross - COST_RH_RT * qty
    st["cash_tv"] = round(st["cash_tv"] + net_tv, 2)
    st["cash_rh"] = round(st["cash_rh"] + net_rh, 2)
    st["closed_trades"] += 1
    if net_tv > 0:
        st["wins"] += 1
    row = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "strategy": strat_key,
        "leg": leg,
        "entry_date": entry_date,
        "exit_date": exit_date,
        "qty": qty,
        "entry_px": entry_px,
        "exit_px": exit_px,
        "gross_usd": round(gross, 2),
        "net_tv_usd": round(net_tv, 2),
        "net_rh_usd": round(net_rh, 2),
        "reason": reason,
    }
    append_csv(TRADES_CSV, row)
    return row


def process_day(state: dict[str, Any], ind: dict[str, Any], force: bool = False) -> list[str]:
    dt = ind["date"]
    state["last_market"] = ind
    if state.get("last_run_date") == dt and not force:
        save_state(state)
        return [f"Already evaluated {dt}."]

    actions: list[str] = []
    c, l, ph = ind["close"], ind["low"], ind["prev_high"]
    ibs, rsi2, atr = ind["ibs"], ind["rsi2"], ind["atr14"]

    # Strategy E
    se = state["strategy_e"]
    if se["tac_qty"] > 0 and se["tac_stop"] is not None and l <= se["tac_stop"]:
        tr = record_trade("Strategy_E", "tactical", se["tac_entry_date"], dt, se["tac_qty"], se["tac_entry"], se["tac_stop"], "stop_loss", se)
        actions.append(f"[E] STOP-OUT Tactical {se['tac_qty']} NES @ {se['tac_stop']:.2f} (TV {tr['net_tv_usd']:+.2f})")
        se["tac_qty"], se["tac_entry"], se["tac_entry_date"], se["tac_stop"], se["tac_days"] = 0, 0.0, None, None, 0

    if se["core_qty"] == 0 and ind["above_200_entry"]:
        se["core_qty"], se["core_entry"], se["core_entry_date"] = 1, c, dt
        actions.append(f"[E] BUY Core 1 NES @ {c:.2f} (> 200-SMA {ind['sma200']:.2f})")
    elif se["core_qty"] > 0 and ind["below_200_exit"]:
        tr = record_trade("Strategy_E", "core", se["core_entry_date"], dt, se["core_qty"], se["core_entry"], c, "below_200sma", se)
        actions.append(f"[E] SELL Core {se['core_qty']} NES @ {c:.2f} (Below 200-SMA | TV {tr['net_tv_usd']:+.2f})")
        se["core_qty"], se["core_entry"], se["core_entry_date"] = 0, 0.0, None
        if se["tac_qty"] > 0:
            tr2 = record_trade("Strategy_E", "tactical", se["tac_entry_date"], dt, se["tac_qty"], se["tac_entry"], c, "regime_exit", se)
            actions.append(f"[E] SELL Tactical {se['tac_qty']} NES @ {c:.2f} (Regime break | TV {tr2['net_tv_usd']:+.2f})")
            se["tac_qty"], se["tac_entry"], se["tac_entry_date"], se["tac_stop"], se["tac_days"] = 0, 0.0, None, None, 0

    if se["tac_qty"] > 0:
        se["tac_days"] += 1
        if ibs > 0.80 or c > ph or se["tac_days"] >= 8:
            why = "ibs>0.80" if ibs > 0.80 else ("close>prev_high" if c > ph else "max_8d")
            tr = record_trade("Strategy_E", "tactical", se["tac_entry_date"], dt, se["tac_qty"], se["tac_entry"], c, why, se)
            actions.append(f"[E] SELL Tactical {se['tac_qty']} NES @ {c:.2f} ({why} | TV {tr['net_tv_usd']:+.2f})")
            se["tac_qty"], se["tac_entry"], se["tac_entry_date"], se["tac_stop"], se["tac_days"] = 0, 0.0, None, None, 0
    elif se["core_qty"] > 0 and ibs < 0.20:
        stop_px = round_tick(c - 2.5 * atr)
        se["tac_qty"], se["tac_entry"], se["tac_entry_date"], se["tac_stop"], se["tac_days"] = 1, c, dt, stop_px, 0
        actions.append(f"[E] BUY Tactical +1 NES @ {c:.2f} | Stop {stop_px:.2f} (IBS={ibs:.2f})")

    # Strategy C
    sc = state["strategy_c"]
    if sc["qty"] > 0 and sc["stop"] is not None and l <= sc["stop"]:
        tr = record_trade("Strategy_C", "ladder", sc["entry_date"], dt, sc["qty"], sc["avg_entry"], sc["stop"], "stop_loss", sc)
        actions.append(f"[C] STOP-OUT {sc['qty']} NES @ {sc['stop']:.2f} (TV {tr['net_tv_usd']:+.2f})")
        sc["qty"], sc["avg_entry"], sc["entry_date"], sc["stop"], sc["days"] = 0, 0.0, None, None, 0

    if sc["qty"] > 0:
        sc["days"] += 1
        if ibs > 0.80 or c > ph or sc["days"] >= 8:
            why = "ibs>0.80" if ibs > 0.80 else ("close>prev_high" if c > ph else "max_8d")
            tr = record_trade("Strategy_C", "ladder", sc["entry_date"], dt, sc["qty"], sc["avg_entry"], c, why, sc)
            actions.append(f"[C] SELL {sc['qty']} NES @ {c:.2f} ({why} | TV {tr['net_tv_usd']:+.2f})")
            sc["qty"], sc["avg_entry"], sc["entry_date"], sc["stop"], sc["days"] = 0, 0.0, None, None, 0
        elif sc["qty"] == 1 and ind["above_200"] and c < sc["avg_entry"] and rsi2 < 15.0:
            sc["avg_entry"] = round((sc["avg_entry"] + c) / 2.0, 2)
            sc["qty"] = 2
            sc["stop"] = round_tick(sc["avg_entry"] - 2.5 * atr)
            actions.append(f"[C] SCALE-IN +1 NES (2 NES avg {sc['avg_entry']:.2f}) | Stop {sc['stop']:.2f}")
    elif ind["above_200"] and ibs < 0.20:
        stop_px = round_tick(c - 2.5 * atr)
        sc["qty"], sc["avg_entry"], sc["entry_date"], sc["stop"], sc["days"] = 1, c, dt, stop_px, 0
        actions.append(f"[C] BUY 1 NES @ {c:.2f} | Stop {stop_px:.2f} (IBS={ibs:.2f})")

    state["last_run_date"] = dt
    state["last_actions"] = actions if actions else ["HOLD / NO SIGNAL"]

    e_unr = (
        ((c - se["core_entry"]) * MULTIPLIER * se["core_qty"] if se["core_qty"] else 0.0)
        + ((c - se["tac_entry"]) * MULTIPLIER * se["tac_qty"] if se["tac_qty"] else 0.0)
    )
    c_unr = (c - sc["avg_entry"]) * MULTIPLIER * sc["qty"] if sc["qty"] else 0.0

    append_csv(
        JOURNAL_CSV,
        {
            "date": dt,
            "es_close": c,
            "sma200": ind["sma200"],
            "ibs": ind["ibs"],
            "rsi2": ind["rsi2"],
            "atr14": ind["atr14"],
            "e_qty": se["core_qty"] + se["tac_qty"],
            "e_eq_tv": round(se["cash_tv"] + e_unr, 2),
            "e_eq_rh": round(se["cash_rh"] + e_unr, 2),
            "c_qty": sc["qty"],
            "c_eq_tv": round(sc["cash_tv"] + c_unr, 2),
            "c_eq_rh": round(sc["cash_rh"] + c_unr, 2),
            "actions": " | ".join(state["last_actions"]),
        },
    )
    save_state(state)
    return state["last_actions"]


def main() -> None:
    p = argparse.ArgumentParser(description="CME NES Paper Trader")
    p.add_argument("--force", action="store_true")
    args = p.parse_args()
    bars = fetch_es_daily("2y")
    ind = compute_indicators(bars)
    state = load_state()
    actions = process_day(state, ind, force=args.force)
    print(f"[NES Paper] {ind['date']} | ES={ind['close']:.2f} vs 200-SMA={ind['sma200']:.2f} ({ind['regime']}) | IBS={ind['ibs']:.2f} | Actions: {actions}")


if __name__ == "__main__":
    main()
