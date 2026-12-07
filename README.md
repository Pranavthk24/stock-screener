# S&P 500 GARP Screener, Options Scanner & Mobile Dashboard

A reusable Python toolkit + mobile-first web dashboard for US S&P 500 **Quality Growth / GARP** stocks and **live options premium selling**.

## Features

1. **`screener.py`** — Screens all ~500 S&P 500 stocks on growth, ROIC, operating margins, FCF yield, forward P/E, PEG, and 200-day moving average trend.
2. **`options_scanner.py`** — Pulls live Nasdaq option chains, calculates Black-Scholes IV & Delta, and ranks Cash-Secured Puts and Covered Calls by annualized yield and cash premium.
3. **`build_dashboard.py`** — Generates a dark-mode, mobile-friendly static web dashboard in `docs/index.html` with interactive filters (Puts/Calls, Weekly vs. Monthly DTE, Max Collateral, Safer Delta, GARP Uptrend vs. Pullback).
4. **`.github/workflows/update-dashboard.yml`** — Automatically refreshes the dashboard **3 times every trading day (Mon–Fri)** on GitHub Actions—even when your laptop is turned off.

---

## View on Your Phone 24/7 (Free via GitHub Pages)

Because your laptop may be closed while you're away, hosting on **GitHub Pages + GitHub Actions** keeps the dashboard live and auto-updating 24/7 for free:

1. Create a new repository on GitHub (e.g., `stock-screener`).
2. Push this folder from your terminal:
   ```bash
   cd /home/pranavt24/stock-screener
   git init -b main
   git add .
   git commit -m "Initial GARP & options dashboard"
   git remote add origin https://github.com/<YOUR_USERNAME>/stock-screener.git
   git push -u origin main
   ```
3. In your GitHub repo:
   - Go to **Settings → Pages → Source: Deploy from a branch → Branch: `main`, Folder: `/docs` → Save**.
   - Go to **Settings → Actions → General → Workflow permissions → Read and write permissions → Save**.
4. Bookmark `https://<YOUR_USERNAME>.github.io/stock-screener/` on your phone (or tap **Add to Home Screen** on iOS/Android so it opens like a native app).

To trigger an instant refresh from your phone anytime, open the repo in the GitHub app → **Actions** → **Update Stock & Options Dashboard** → **Run workflow**.

---

## Local Commands

```bash
cd /home/pranavt24/stock-screener
chmod +x update_all.sh
./update_all.sh

# Preview locally in a browser:
python3 -m http.server 8505 --directory docs
```
