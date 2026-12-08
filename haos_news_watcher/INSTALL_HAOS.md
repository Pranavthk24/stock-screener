# 24/7 Market-Moving Breaking News Watcher — HAOS Install Guide

This runs natively on your always-on **Home Assistant OS (Raspberry Pi)** with **zero extra packages** and pushes breaking headlines straight to your **Pixel 11 Pro XL** (`notify.mobile_app_pixel_11_pro_xl`) every 2 minutes.

## Sources Monitored Automatically
- **Free Live Wires (active out of the box):** CNBC Top / Markets / Earnings, MarketWatch Real-Time & Top Stories, Federal Reserve Press Releases, SEC EDGAR `8-K` Filings (watchlist), Google Business Breaking, Investing.com
- **Optional Seconds-Level Pro Wires:** Drop in a free **Finnhub** API key (`finnhub.io`) and/or **Alpaca / Benzinga** key (`alpaca.markets`) into `/config/scripts/news_config.json` anytime—no code changes needed.

---

## Quick 4-Step Setup on Home Assistant OS

### Step 1: Copy the Script to HAOS
Open the **Terminal & SSH** add-on in Home Assistant and run:
```bash
mkdir -p /config/scripts
curl -sSL https://raw.githubusercontent.com/Pranavthk24/stock-screener/main/haos_news_watcher/market_news_watcher.py -o /config/scripts/market_news_watcher.py
curl -sSL https://raw.githubusercontent.com/Pranavthk24/stock-screener/main/haos_news_watcher/news_config.json -o /config/scripts/news_config.json
```
*(Or copy both files manually using your **File editor** add-on into `/config/scripts/`.)*

### Step 2: Test It Once in HAOS Terminal
```bash
python3 /config/scripts/market_news_watcher.py --dry-run
```
You should immediately see valid JSON with `"alerts": [...]` showing live breaking headlines.

### Step 3: Add `shell_command` & Toggle to `configuration.yaml`
Using **File editor**, open `/config/configuration.yaml` and add the snippet from `haos_configuration_snippet.yaml`:
```yaml
input_boolean:
  market_news_alerts:
    name: Market Breaking News Alerts
    icon: mdi:chart-line
    initial: true

shell_command:
  check_market_news: "python3 /config/scripts/market_news_watcher.py"
```
Then restart Home Assistant (**Developer Tools → YAML → Restart**).

### Step 4: Create the Automation
1. In Home Assistant, go to **Settings → Automations & Scenes → + Create Automation → Create new automation**.
2. Click the **⋮ menu (top right) → Edit in YAML**.
3. Paste the full contents of `haos_automation.yaml` and click **Save**.

---

## Tuning Noise & Pro APIs Later
Edit `/config/scripts/news_config.json` anytime (no HA restart needed!):
- **Too many notifications?** Change `"high_impact_only": false` → `"high_impact_only": true` (only Fed/CPI/tariffs/earnings/M&A + your watchlist).
- **Add faster Benzinga / Finnhub feeds:** Paste your free API keys into `"finnhub_api_key"` or `"alpaca_api_key"` / `"alpaca_api_secret"`.
- **Mute temporarily:** Flip the **Market Breaking News Alerts** toggle (`input_boolean.market_news_alerts`) off in Home Assistant!
