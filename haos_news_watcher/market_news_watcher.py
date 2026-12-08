#!/usr/bin/env python3
"""
24/7 Market-Moving Breaking News Watcher for Home Assistant OS

Zero external dependencies (Python 3 standard library only).
Polls live financial RSS wires (CNBC, MarketWatch, Federal Reserve, SEC 8-K,
Google Business, Investing.com) plus optional real-time Finnhub and
Alpaca/Benzinga APIs in parallel, deduplicates across sources, prioritizes
market-moving & watchlist stories, and prints JSON for Home Assistant's
shell_command response_variable.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = SCRIPT_DIR / "news_config.json"
DEFAULT_STATE_PATH = SCRIPT_DIR / "news_seen.json"

USER_AGENT = "MarketNewsWatcher/1.0 (HomeAssistant; contact@local.lan)"

FREE_FEEDS: list[tuple[str, str, str]] = [
    # (source_name, feed_type, url)
    ("CNBC Breaking", "rss", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
    ("CNBC Markets", "rss", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
    ("CNBC Earnings", "rss", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839135"),
    ("MarketWatch RT", "rss", "https://feeds.content.dowjones.io/public/rss/mw_realtimeheadlines"),
    ("MarketWatch Top", "rss", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("Federal Reserve", "rss", "https://www.federalreserve.gov/feeds/press_all.xml"),
    ("Google Business", "rss", "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=en-US&gl=US&ceid=US:en"),
    ("Investing.com", "rss", "https://www.investing.com/rss/news_25.rss"),
    (
        "SEC 8-K",
        "sec_atom",
        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&start=0&count=40&output=atom",
    ),
]

HIGH_IMPACT_KEYWORDS = [
    "fed", "fomc", "powell", "rate hike", "rate cut", "interest rate", "treasury", "yield",
    "cpi", "pce", "inflation", "jobs report", "payrolls", "unemployment", "gdp", "recession",
    "tariff", "tariffs", "sanction", "export control", "shutdown", "war", "iran", "china", "oil",
    "earnings", "guidance", "beats", "misses", "revenue", "profit warning", "outlook",
    "merger", "acquire", "acquisition", "buyout", "takeover", "spin-off", "antitrust", "doj", "sec",
    "upgrade", "downgrade", "price target", "buyback", "dividend", "layoffs", "bankruptcy",
    "plunge", "plunges", "surge", "surges", "soars", "tumbles", "halted", "circuit breaker",
]

DEFAULT_WATCHLIST = [
    # GARP Shortlist
    "STX", "SEAGATE", "LRCX", "LAM RESEARCH", "AMAT", "APPLIED MATERIALS",
    "NTAP", "NETAPP", "AVGO", "BROADCOM", "RDDT", "REDDIT", "KEYS", "KEYSIGHT",
    "KLAC", "KLA", "APP", "APPLOVIN", "CSCO", "CISCO", "VRT", "VERTIV",
    "APH", "AMPHENOL", "FIX", "COMFORT SYSTEMS", "COP", "CONOCOPHILLIPS",
    "VISA", "FFIV", "TEL", "TE CONNECTIVITY", "TXN", "TEXAS INSTRUMENTS",
    "PARKER-HANNIFIN", "JCI", "JOHNSON CONTROLS",
    # Mega-caps / market bellwethers
    "NVDA", "NVIDIA", "AAPL", "APPLE", "MSFT", "MICROSOFT", "GOOG", "GOOGL", "ALPHABET",
    "META", "AMZN", "AMAZON", "TSLA", "TESLA", "AMD", "TSMC", "S&P 500", "NASDAQ", "DOW",
]

STOPWORDS = {
    "the", "a", "an", "to", "of", "in", "on", "for", "with", "at", "by", "from", "as",
    "is", "are", "was", "were", "be", "has", "have", "had", "it", "its", "this", "that",
    "after", "amid", "over", "into", "about", "more", "new", "says", "say", "report",
    "reports", "stock", "stocks", "shares", "market", "markets", "today", "why", "how",
}


def load_config(path: Path) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "finnhub_api_key": "",
        "alpaca_api_key": "",
        "alpaca_api_secret": "",
        "watchlist": DEFAULT_WATCHLIST,
        "max_alerts_per_run": 6,
        "first_run_preview_count": 3,
        "max_age_minutes": 90,
        "sec_watchlist_only": True,
        "high_impact_only": False,
    }
    if path.exists():
        try:
            user_cfg = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(user_cfg, dict):
                cfg.update(user_cfg)
        except Exception:
            pass
    return cfg


def clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def parse_pub_ts(date_str: str | None) -> float:
    if not date_str:
        return time.time()
    s = date_str.strip()
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return time.time()


def title_tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", title.lower())
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def is_similar_title(tokens_a: set[str], tokens_b: set[str]) -> bool:
    if not tokens_a or not tokens_b:
        return False
    inter = len(tokens_a & tokens_b)
    smaller = min(len(tokens_a), len(tokens_b))
    if smaller <= 2:
        return inter == smaller
    return (inter / smaller) >= 0.65


def fetch_rss_feed(name: str, feed_type: str, url: str) -> list[dict[str, Any]]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=12) as resp:
        body = resp.read()

    root = ET.fromstring(body)
    items: list[dict[str, Any]] = []

    if feed_type == "sec_atom":
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("a:entry", ns):
            title = clean_text(entry.findtext("a:title", default="", namespaces=ns))
            link_el = entry.find("a:link", ns)
            link = link_el.attrib.get("href", "") if link_el is not None else ""
            updated = entry.findtext("a:updated", default="", namespaces=ns)
            summary = clean_text(entry.findtext("a:summary", default="", namespaces=ns))
            if title:
                items.append(
                    {
                        "source": name,
                        "feed_type": feed_type,
                        "title": title,
                        "summary": summary[:180],
                        "url": link,
                        "ts": parse_pub_ts(updated),
                    }
                )
        return items

    for item in root.findall(".//item"):
        title = clean_text(item.findtext("title"))
        # Strip trailing " - Source Name" from Google News titles for cleaner matching
        if name == "Google Business" and " - " in title:
            parts = title.rsplit(" - ", 1)
            title = parts[0].strip()
            src_label = parts[1].strip()
        else:
            src_label = name
        link = clean_text(item.findtext("link"))
        pub = item.findtext("pubDate") or item.findtext("{http://purl.org/dc/elements/1.1/}date")
        desc = clean_text(item.findtext("description"))
        if title:
            items.append(
                {
                    "source": src_label,
                    "feed_type": feed_type,
                    "title": title,
                    "summary": desc[:180],
                    "url": link,
                    "ts": parse_pub_ts(pub),
                }
            )
    return items


def fetch_finnhub(api_key: str) -> list[dict[str, Any]]:
    url = f"https://finnhub.io/api/v1/news?category=general&token={urllib.parse.quote(api_key)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    items: list[dict[str, Any]] = []
    for row in data[:40]:
        title = clean_text(row.get("headline"))
        if not title:
            continue
        items.append(
            {
                "source": f"Finnhub/{row.get('source', 'Wire')}",
                "feed_type": "api",
                "title": title,
                "summary": clean_text(row.get("summary"))[:180],
                "url": row.get("url", ""),
                "ts": float(row.get("datetime") or time.time()),
            }
        )
    return items


def fetch_alpaca_benzinga(api_key: str, api_secret: str) -> list[dict[str, Any]]:
    url = "https://data.alpaca.markets/v1beta1/news?limit=35&sort=desc"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "APCA-API-KEY-ID": api_key,
            "APCA-API-SECRET-KEY": api_secret,
        },
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    items: list[dict[str, Any]] = []
    for row in payload.get("news", []):
        title = clean_text(row.get("headline"))
        if not title:
            continue
        syms = row.get("symbols") or []
        sym_prefix = f"[{','.join(syms[:3])}] " if syms else ""
        items.append(
            {
                "source": f"Benzinga/{row.get('source', 'Alpaca')}",
                "feed_type": "api",
                "title": sym_prefix + title,
                "summary": clean_text(row.get("summary"))[:180],
                "url": row.get("url", ""),
                "ts": parse_pub_ts(row.get("created_at")),
            }
        )
    return items


def classify_item(item: dict[str, Any], watchlist_terms: list[str]) -> tuple[str, list[str]]:
    """Return (priority, matched_tags). priority is 'high' or 'normal'."""
    haystack_upper = f" {item['title']} {item.get('summary', '')} ".upper()
    haystack_lower = haystack_upper.lower()
    tags: list[str] = []

    if item["source"] == "Federal Reserve":
        tags.append("FED")

    for term in watchlist_terms:
        t_up = term.upper().strip()
        if not t_up:
            continue
        # Short tickers require word boundaries so "V" or "APP" don't false-match normal words
        if len(t_up) <= 4 and t_up.isalpha():
            if re.search(rf"(?<![A-Z]){re.escape(t_up)}(?![A-Z])", item["title"]):
                tags.append(t_up)
        else:
            if t_up in haystack_upper:
                tags.append(t_up)

    macro_hit = False
    for kw in HIGH_IMPACT_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", haystack_lower):
            macro_hit = True
            break

    if tags or macro_hit or item["source"] == "Federal Reserve":
        return "high", tags[:3]
    return "normal", []


def load_seen_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"initialized": False, "urls": {}, "titles": [], "recent": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("recent", [])
            return data
    except Exception:
        pass
    return {"initialized": False, "urls": {}, "titles": [], "recent": []}


def save_seen_state(path: Path, state: dict[str, Any]) -> None:
    now = time.time()
    cutoff = now - 7 * 86400
    urls = {k: v for k, v in state.get("urls", {}).items() if v >= cutoff}
    titles = [t for t in state.get("titles", []) if t.get("ts", 0) >= cutoff][-600:]
    recent = state.get("recent", [])[:20]
    clean_state = {"initialized": True, "urls": urls, "titles": titles, "recent": recent}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(clean_state, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    p = argparse.ArgumentParser(description="Market-Moving Breaking News Watcher for HAOS")
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    p.add_argument("--state", type=Path, default=DEFAULT_STATE_PATH)
    p.add_argument("--seed-only", action="store_true", help="Mark current headlines as seen without emitting alerts")
    p.add_argument("--dry-run", action="store_true", help="Do not update seen state file")
    args = p.parse_args()

    cfg = load_config(args.config)
    state = load_seen_state(args.state)
    first_run = not state.get("initialized", False)

    all_items: list[dict[str, Any]] = []
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = []
        for name, ftype, url in FREE_FEEDS:
            futs.append((name, pool.submit(fetch_rss_feed, name, ftype, url)))
        if cfg.get("finnhub_api_key"):
            futs.append(("Finnhub", pool.submit(fetch_finnhub, cfg["finnhub_api_key"])))
        if cfg.get("alpaca_api_key") and cfg.get("alpaca_api_secret"):
            futs.append(
                ("Alpaca/Benzinga", pool.submit(fetch_alpaca_benzinga, cfg["alpaca_api_key"], cfg["alpaca_api_secret"]))
            )

        for name, fut in futs:
            try:
                all_items.extend(fut.result())
            except Exception as exc:
                errors.append(f"{name}: {exc}")

    # Sort newest first
    all_items.sort(key=lambda x: x["ts"], reverse=True)

    now = time.time()
    max_age_sec = float(cfg.get("max_age_minutes", 90)) * 60.0
    watchlist_terms = [str(w) for w in cfg.get("watchlist", DEFAULT_WATCHLIST)]

    seen_urls: dict[str, float] = dict(state.get("urls", {}))
    seen_title_sets: list[set[str]] = [set(t.get("tokens", [])) for t in state.get("titles", [])]
    seen_titles_list: list[dict[str, Any]] = list(state.get("titles", []))

    fresh_candidates: list[dict[str, Any]] = []

    for item in all_items:
        url_hash = hashlib.sha1((item["url"] or item["title"]).encode("utf-8")).hexdigest()[:16]
        toks = title_tokens(item["title"])

        # Skip if already seen by URL or fuzzy title match
        if url_hash in seen_urls:
            continue
        if any(is_similar_title(toks, prev) for prev in seen_title_sets):
            seen_urls[url_hash] = now
            continue

        # Record as seen
        seen_urls[url_hash] = now
        seen_title_sets.append(toks)
        seen_titles_list.append({"tokens": sorted(toks), "ts": now})

        # Filter stale backlog items (> max_age_minutes old)
        if not first_run and (now - item["ts"]) > max_age_sec:
            continue

        priority, tags = classify_item(item, watchlist_terms)

        # SEC 8-K fires on every tiny public fund; keep only watchlist matches if configured
        if item["feed_type"] == "sec_atom" and cfg.get("sec_watchlist_only", True) and not tags:
            continue

        if cfg.get("high_impact_only", False) and priority != "high":
            continue

        item["priority"] = priority
        item["tags"] = tags
        item["id"] = url_hash
        fresh_candidates.append(item)

    # Build rolling 20-headline feed for the HAOS dashboard card
    recent_feed: list[dict[str, Any]] = list(state.get("recent", []))
    existing_recent_ids = {r.get("id") for r in recent_feed}
    new_feed_entries: list[dict[str, Any]] = []

    # On an upgrade where state already existed but recent is empty, seed recent from top live items
    feed_source = fresh_candidates
    if not recent_feed and not feed_source:
        for item in all_items[:40]:
            priority, tags = classify_item(item, watchlist_terms)
            if item["feed_type"] == "sec_atom" and cfg.get("sec_watchlist_only", True) and not tags:
                continue
            item_copy = dict(item)
            item_copy["priority"] = priority
            item_copy["tags"] = tags
            item_copy["id"] = hashlib.sha1((item["url"] or item["title"]).encode("utf-8")).hexdigest()[:16]
            feed_source.append(item_copy)
            if len(feed_source) >= 20:
                break

    for item in feed_source[:20]:
        if item["id"] in existing_recent_ids:
            continue
        existing_recent_ids.add(item["id"])
        tag_str = f" [{' '.join(item['tags'])}]" if item.get("tags") else ""
        icon = "🚨" if item["priority"] == "high" else "📰"
        pub_local = datetime.fromtimestamp(item["ts"]).strftime("%b %d %I:%M %p")
        new_feed_entries.append(
            {
                "id": item["id"],
                "icon": icon,
                "source": f"{item['source']}{tag_str}",
                "title": item["title"],
                "url": item["url"] or "https://pranavthk24.github.io/stock-screener/",
                "priority": item["priority"],
                "time": pub_local,
                "ts": item["ts"],
            }
        )

    recent_feed = (new_feed_entries + recent_feed)[:20]

    if not args.dry_run:
        save_seen_state(
            args.state,
            {"initialized": True, "urls": seen_urls, "titles": seen_titles_list, "recent": recent_feed},
        )

    if args.seed_only:
        print(json.dumps({"count": 0, "seeded": len(seen_urls), "alerts": [], "recent": recent_feed, "errors": errors}))
        return

    # Prioritize high-impact & watchlist items first, then newest
    fresh_candidates.sort(key=lambda x: (0 if x["priority"] == "high" else 1, -x["ts"]))

    limit = int(cfg.get("first_run_preview_count", 3)) if first_run else int(cfg.get("max_alerts_per_run", 6))
    selected = fresh_candidates[:limit]
    overflow = fresh_candidates[limit:]

    alerts: list[dict[str, Any]] = []
    for item in selected:
        tag_str = f" [{' '.join(item['tags'])}]" if item["tags"] else ""
        icon = "🚨" if item["priority"] == "high" else "📰"
        alerts.append(
            {
                "title": f"{icon} {item['source']}{tag_str}",
                "message": item["title"],
                "url": item["url"] or "https://pranavthk24.github.io/stock-screener/",
                "priority": item["priority"],
                "channel": "market_breaking" if item["priority"] == "high" else "market_news",
                "tag": f"mkt_{item['id']}",
            }
        )

    # Bundle overflow headlines into 1 digest alert so phone never gets flooded during a burst
    if overflow and not first_run:
        bullets = "\n".join(f"• {x['title']} ({x['source']})" for x in overflow[:5])
        alerts.append(
            {
                "title": f"📰 +{len(overflow)} More Market Headlines",
                "message": bullets,
                "url": "https://pranavthk24.github.io/stock-screener/",
                "priority": "normal",
                "channel": "market_news",
                "tag": "mkt_digest",
            }
        )

    high_recent = [r for r in recent_feed if r.get("priority") == "high"][:8]

    print(
        json.dumps(
            {
                "count": len(alerts),
                "first_run": first_run,
                "fetched_total": len(all_items),
                "updated": datetime.now().strftime("%b %d, %I:%M %p"),
                "alerts": alerts,
                "recent": recent_feed,
                "high_recent": high_recent,
                "errors": errors,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
