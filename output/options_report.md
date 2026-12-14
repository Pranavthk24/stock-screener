# Live Options & Credit Spreads Scan (2026-12-14 14:34)

- **Tickers scanned:** 23 (STX, AVGO, LRCX, AMAT, NTAP, RDDT, KEYS, KLAC, APP, CSCO, CIEN, VRT, FIX, APH, V, TPL, COP, FFIV, TEL, TXN, PH, JCI, A)
- **Filters:** OTM `0.12–0.42` |Delta|, `3–55` DTE, Bid-Ask spread `<= 20%`, OI `>= 10` (or Vol `>= 5`)
- **`⚠️` in NextEarn:** Earnings date falls **on or before** contract expiration (elevated gap risk).

## 1. Top Defined-Risk Bull Put Credit Spreads (Best RoR per Stock)
| Ticker   | Strategy   | Spot    | Expiry     |   DTE | Legs (Short/Long)   | Credit   | MaxRisk   | RoR   | AnnRoR   | POP   |   Delta | NextEarn   |   ShortOI |
|:---------|:-----------|:--------|:-----------|------:|:--------------------|:---------|:----------|:------|:---------|:------|--------:|:-----------|----------:|
| AVGO     | BULL_PUT   | $362.28 | 2026-12-18 |     4 | $340/$335 ($5w)     | $204     | $296      | 69.2% | 6315%    | 75%   |   -0.25 | 2027-03-11 |      9361 |

## 2. Monthly Bull Put Credit Spreads (25–48 DTE, Best per Stock)
_No matching credit spreads._

## 3. Top Bear Call Credit Spreads (Best RoR per Stock)
| Ticker   | Strategy   | Spot    | Expiry     |   DTE | Legs (Short/Long)   | Credit   | MaxRisk   | RoR   | AnnRoR   | POP   |   Delta | NextEarn   |   ShortOI |
|:---------|:-----------|:--------|:-----------|------:|:--------------------|:---------|:----------|:------|:---------|:------|--------:|:-----------|----------:|
| STX      | BEAR_CALL  | $525.97 | 2026-12-18 |     4 | $550/$560 ($10w)    | $240     | $760      | 31.6% | 2882%    | 66%   |    0.34 | 2027-01-27 |       424 |

## 4. Highest Annualized Yield — Cash-Secured Puts (Best Date per Stock)
| Ticker   | Type   | Spot    | Expiry     |   DTE | Strike   | Bid/Ask       | Prem/Ctr   | Collat   | ROC   | AnnYld   | IV   |   Delta | NextEarn   | OI/Vol   |
|:---------|:-------|:--------|:-----------|------:|:---------|:--------------|:-----------|:---------|:------|:---------|:-----|--------:|:-----------|:---------|
| STX      | PUT    | $525.97 | 2026-12-18 |     4 | $480.00  | $13.60/$14.40 | $1,400     | $48,000  | 2.92% | 266.1%   | 152% |   -0.26 | 2027-01-27 | 347/0    |
| AVGO     | PUT    | $362.28 | 2026-12-18 |     4 | $340.00  | $5.50/$6.25   | $588       | $34,000  | 1.73% | 157.7%   | 98%  |   -0.25 | 2027-03-11 | 9361/13  |

## 5. Highest Annualized Yield — Covered Calls (Best Date per Stock)
| Ticker   | Type   | Spot    | Expiry     |   DTE | Strike   | Bid/Ask       | Prem/Ctr   | Collat   | ROC   | AnnYld   | IV   |   Delta | NextEarn   | OI/Vol   |
|:---------|:-------|:--------|:-----------|------:|:---------|:--------------|:-----------|:---------|:------|:---------|:-----|--------:|:-----------|:---------|
| STX      | CALL   | $525.97 | 2026-12-18 |     4 | $550.00  | $11.10/$11.60 | $1,135     | $52,597  | 2.16% | 196.9%   | 94%  |    0.34 | 2027-01-27 | 424/0    |

## 6. Monthly Income Sweet Spot (25–48 DTE Cash-Secured Puts)
_No matching contracts._
