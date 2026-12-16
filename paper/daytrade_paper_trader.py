#!/usr/bin/env python3
"""
Automated Daily US Stock Day-Trade Scanner & Paper Trader for GitHub Actions & Dashboard.

Strategy S2 (Dual-Regime High-Selectivity Mean Reversion):
  - BULL tape (SPY Prev Close > 50-SMA):
      Long top oversold liquid stock (Prev Close > 50-SMA, Prev RSI(2) < 15, Prev IBS < 0.25,
      ATR% >= 1.5%, Open Gap -2.0%..+0.5%).
      Entry: Open | Stop: Entry - 0.70*ATR(14) | TP: Entry + 1.00*ATR(14) | Hard EOD exit
  - BEAR tape (SPY Prev Close <= 50-SMA):
      Short top overbought bounce (Prev Close < 50-SMA, Prev RSI(2) > 85, Prev IBS > 0.75,
      ATR% >= 1.8%, Open Gap -0.3%..+3.0%).
      Entry: Open | Stop: Entry + 0.70*ATR(14) | TP: Entry - 1.00*ATR(14) | Hard EOD exit

Modes:
  python3 daytrade_paper_trader.py scan     # Run after 9:31 AM ET: pick stock & open paper trade
  python3 daytrade_paper_trader.py settle   # Run after 4:05 PM ET: settle via exact 15m intraday bars
  python3 daytrade_paper_trader.py auto     # Auto-select scan vs settle based on NY time
"""

from __future__ import annotations

import argparse
import csv
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "daytrade_state.json"
TRADES_CSV = BASE_DIR / "daytrade_trades.csv"
JOURNAL_CSV = BASE_DIR / "daytrade_daily_journal.csv"

START_CAPITAL = 10000.0
RISK_PCT = 0.01
SLIP_RT = 0.0006
NY_TZ = ZoneInfo("America/New_York")

UNIVERSE = [
    "SPY", "NVDA", "TSLA", "AAPL", "MSFT", "META", "AMZN", "GOOGL", "AMD", "AVGO",
    "NFLX", "PLTR", "MU", "LRCX", "AMAT", "QCOM", "CRM", "ORCL", "PANW", "CRWD",
    "NOW", "ANET", "JPM", "GS", "V", "MA", "UNH", "LLY", "XOM", "CVX",
    "CAT", "GE", "UBER", "COIN", "COST", "WMT", "HD", "BA",
]


def fetch_bars(sym: str, range_str: str = "6mo", interval: str = "1d") -> list[dict[str, Any]]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={range_str}&interval={interval}"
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
                "date": dt_ny.strftime("%Y-%m-%d"),
                "hm": dt_ny.hour * 60 + dt_ny.minute,
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
            }
        )
    return bars


def compute_prev_features(bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    if len(bars) < 55:
        return None
    today = bars[-1]
    hist = bars[:-1]
    closes = [b["close"] for b in hist]
    highs = [b["high"] for b in hist]
    lows = [b["low"] for b in hist]

    sma50 = sum(closes[-50:]) / 50.0
    ag = al = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g, lo = max(d, 0.0), max(-d, 0.0)
        if i == 1:
            ag, al = g, lo
        else:
            ag = 0.5 * g + 0.5 * ag
            al = 0.5 * lo + 0.5 * al
    rsi2 = 100.0 if al == 0 else 100.0 - (100.0 / (1.0 + ag / al))

    atr = 0.0
    for i in range(1, len(hist)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        atr = tr if i == 1 else (tr + 13.0 * atr) / 14.0

    prev = hist[-1]
    rng = prev["high"] - prev["low"]
    ibs = (prev["close"] - prev["low"]) / rng if rng > 0 else 0.5
    gap = (today["open"] - prev["close"]) / prev["close"]

    return {
        "date": today["date"],
        "open": today["open"],
        "high": today["high"],
        "low": today["low"],
        "close": today["close"],
        "prev_close": prev["close"],
        "prev_sma50": sma50,
        "prev_rsi2": rsi2,
        "prev_ibs": ibs,
        "prev_atr14": atr,
        "prev_atr_pct": atr / prev["close"],
        "gap_pct": gap,
    }


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "updated_utc": datetime.now(timezone.utc).isoformat(),
        "start_capital": START_CAPITAL,
        "equity": START_CAPITAL,
        "open_trade": None,
        "last_scan_date": None,
        "last_scan": {},
        "closed_trades": 0,
        "wins": 0,
        "total_net_usd": 0.0,
    }


def save_state(st: dict[str, Any]) -> None:
    st["updated_utc"] = datetime.now(timezone.utc).isoformat()
    STATE_FILE.write_text(json.dumps(st, indent=2), encoding="utf-8")


def append_csv(path: Path, row: dict[str, Any]) -> None:
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not exists:
            w.writeheader()
        w.writerow(row)


def run_scan(long_only: bool = False, force: bool = False) -> None:
    st = load_state()
    if st["open_trade"] is not None:
        print(f"[DayTrade] Open trade already exists ({st['open_trade']['ticker']} on {st['open_trade']['date']}) — skipping scan.")
        return

    feats: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch_bars, sym, "6mo", "1d"): sym for sym in UNIVERSE}
        for f in as_completed(futs):
            sym = futs[f]
            try:
                ft = compute_prev_features(f.result())
                if ft:
                    feats[sym] = ft
            except Exception:
                pass

    spy = feats.get("SPY")
    if not spy:
        raise RuntimeError("Failed to fetch SPY data.")

    scan_date = spy["date"]
    if st.get("last_scan_date") == scan_date and not force:
        print(f"[DayTrade] Already scanned {scan_date} — skipping.")
        return

    spy_bull = spy["prev_close"] > spy["prev_sma50"]
    cands = []
    for sym, r in feats.items():
        if sym == "SPY":
            continue
        o, atr, ap, gap = r["open"], r["prev_atr14"], r["prev_atr_pct"], r["gap_pct"]
        rsi2, ibs, pc, s50 = r["prev_rsi2"], r["prev_ibs"], r["prev_close"], r["prev_sma50"]

        if spy_bull:
            if pc > s50 and rsi2 < 15.0 and ibs < 0.25 and -0.020 <= gap <= 0.005 and ap >= 0.015:
                cands.append((-rsi2, sym, "LONG", round(o, 2), round(o - 0.70 * atr, 2), round(o + 1.00 * atr, 2), atr, rsi2, ibs, gap))
        elif not long_only:
            if pc < s50 and rsi2 > 85.0 and ibs > 0.75 and -0.003 <= gap <= 0.030 and ap >= 0.018:
                cands.append((rsi2, sym, "SHORT", round(o, 2), round(o + 0.70 * atr, 2), round(o - 1.00 * atr, 2), atr, rsi2, ibs, gap))

    cands.sort(key=lambda x: x[0], reverse=True)

    # Top 3 closest watchlist tickers
    if spy_bull:
        near_raw = sorted([(r["prev_rsi2"], s, r) for s, r in feats.items() if s != "SPY" and r["prev_close"] > r["prev_sma50"]])[:3]
    else:
        near_raw = sorted([(-r["prev_rsi2"], s, r) for s, r in feats.items() if s != "SPY" and r["prev_close"] < r["prev_sma50"]])[:3]

    watchlist = [
        {
            "ticker": s,
            "open": round(r["open"], 2),
            "gap_pct": round(r["gap_pct"] * 100, 2),
            "prev_rsi2": round(r["prev_rsi2"], 1),
            "prev_ibs": round(r["prev_ibs"], 2),
        }
        for _, s, r in near_raw
    ]

    scan_info: dict[str, Any] = {
        "date": scan_date,
        "regime": "BULL" if spy_bull else "BEAR",
        "spy_prev_close": round(spy["prev_close"], 2),
        "spy_sma50": round(spy["prev_sma50"], 2),
        "qualified_count": len(cands),
        "watchlist": watchlist,
        "status": "NO_SETUP",
    }

    if cands:
        _, sym, side, entry, stop, tp, atr, rsi2, ibs, gap = cands[0]
        risk_sh = abs(entry - stop)
        eq = st["equity"]
        shares = min(int((eq * RISK_PCT) // max(risk_sh, 0.05)), int((eq * 0.98) // entry))
        if shares >= 1:
            risk_usd = round(shares * risk_sh, 2)
            reward_usd = round(shares * abs(tp - entry), 2)
            trade = {
                "date": scan_date,
                "ticker": sym,
                "side": side,
                "entry": entry,
                "stop": stop,
                "target": tp,
                "shares": shares,
                "risk_usd": risk_usd,
                "reward_usd": reward_usd,
                "rr": round(reward_usd / max(risk_usd, 0.01), 2),
                "atr14": round(atr, 2),
                "prev_rsi2": round(rsi2, 1),
                "prev_ibs": round(ibs, 2),
                "gap_pct": round(gap * 100, 2),
            }
            st["open_trade"] = trade
            scan_info["status"] = "OPEN_TRADE"
            scan_info["pick"] = trade

    st["last_scan_date"] = scan_date
    st["last_scan"] = scan_info
    save_state(st)

    append_csv(
        JOURNAL_CSV,
        {
            "date": scan_date,
            "regime": scan_info["regime"],
            "status": scan_info["status"],
            "ticker": st["open_trade"]["ticker"] if st["open_trade"] else "",
            "side": st["open_trade"]["side"] if st["open_trade"] else "",
            "equity": st["equity"],
        },
    )
    print(f"[DayTrade Scan] {scan_date} | Regime={scan_info['regime']} | Status={scan_info['status']} | Pick={st['open_trade']['ticker'] if st['open_trade'] else 'NONE'}")


def run_settle() -> None:
    st = load_state()
    tr = st.get("open_trade")
    if not tr:
        print("[DayTrade Settle] No open trade to settle.")
        return

    sym = tr["ticker"]
    bars = fetch_bars(sym, "5d", "15m")
    day_bars = [b for b in bars if b["date"] == tr["date"] and 570 <= b["hm"] < 960]
    if not day_bars:
        print(f"[DayTrade Settle] No 15m RTH bars yet for {sym} on {tr['date']}.")
        return

    side, entry, stop, tp = tr["side"], tr["entry"], tr["stop"], tr["target"]
    outcome = "EOD"
    exit_px = day_bars[-1]["close"]

    for b in day_bars:
        bo, bh, bl = b["open"], b["high"], b["low"]
        if side == "LONG":
            if bl <= stop:
                outcome, exit_px = "STOP", min(bo, stop)
                break
            if bh >= tp:
                outcome, exit_px = "TP", max(bo, tp)
                break
        else:
            if bh >= stop:
                outcome, exit_px = "STOP", max(bo, stop)
                break
            if bl <= tp:
                outcome, exit_px = "TP", min(bo, tp)
                break

    sign = 1.0 if side == "LONG" else -1.0
    gross = (exit_px - entry) * sign * tr["shares"]
    slip = entry * tr["shares"] * SLIP_RT
    net = round(gross - slip, 2)

    st["equity"] = round(st["equity"] + net, 2)
    st["closed_trades"] += 1
    if net > 0:
        st["wins"] += 1
    st["total_net_usd"] = round(st["total_net_usd"] + net, 2)
    st["open_trade"] = None
    if st.get("last_scan") and st["last_scan"].get("date") == tr["date"]:
        st["last_scan"]["status"] = f"SETTLED_{outcome}"
        st["last_scan"]["settled_net_usd"] = net
        st["last_scan"]["settled_exit_px"] = round(exit_px, 2)
    save_state(st)

    append_csv(
        TRADES_CSV,
        {
            "date": tr["date"],
            "ticker": sym,
            "side": side,
            "shares": tr["shares"],
            "entry": entry,
            "stop": stop,
            "target": tp,
            "exit_px": round(exit_px, 2),
            "outcome": outcome,
            "gross_usd": round(gross, 2),
            "slip_usd": round(slip, 2),
            "net_usd": net,
            "equity_after": st["equity"],
        },
    )
    print(f"[DayTrade Settle] {tr['date']} | {sym} {side} x{tr['shares']} | {entry:.2f} -> {exit_px:.2f} ({outcome}) | Net ${net:+.2f} | Equity ${st['equity']:,.2f}")


def main() -> None:
    p = argparse.ArgumentParser(description="Daily Stock Day-Trade Paper Trader")
    p.add_argument("cmd", choices=["scan", "settle", "auto"], default="auto", nargs="?")
    p.add_argument("--long-only", action="store_true")
    p.add_argument("--force", action="store_true")
    args = p.parse_args()

    if args.cmd == "scan":
        run_scan(long_only=args.long_only, force=args.force)
    elif args.cmd == "settle":
        run_settle()
    else:
        now_ny = datetime.now(NY_TZ)
        hm = now_ny.hour * 60 + now_ny.minute
        if hm >= 16 * 60 + 5:
            run_settle()
        elif hm >= 9 * 60 + 31:
            run_scan(long_only=args.long_only, force=args.force)
        else:
            print(f"[DayTrade Auto] NY time is {now_ny.strftime('%H:%M')} (pre-open) — waiting for 9:31 AM ET.")


if __name__ == "__main__":
    main()
