#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
.venv/bin/python screener.py --refresh --top 25
.venv/bin/python options_scanner.py --min-delta 0.12 --max-delta 0.42 --top 15
.venv/bin/python generate_research.py
.venv/bin/python build_dashboard.py
