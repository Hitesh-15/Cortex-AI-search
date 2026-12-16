# Third-Party Licenses, Data Sources & Attributions

Cortex Markets (`v7.4.0`) uses only permissive open-source libraries, official U.S. government public-domain APIs, and explicit personal-research feeds.

## 1. Python & Cryptography Libraries
- **Python 3 Standard Library** — Python Software Foundation License (PSF-2.0)
- **Requests (`psf/requests`)** — Apache License 2.0
- **Cryptography (`pyca/cryptography`)** — Dual-licensed under Apache License 2.0 and BSD 3-Clause License
- **Google Auth (`googleapis/google-auth-library-python`)** — Apache License 2.0
- **MCP Python SDK (`modelcontextprotocol/python-sdk`, `mcp==2.3.0`)** — MIT License
- **pypdf (`py-pdf/pypdf`)** — BSD 3-Clause License
- **Selenium (`SeleniumHQ/selenium`)** — Apache License 2.0

## 2. Local Inference Runtime & Model Weights
- **Ollama (`ollama/ollama`)** — MIT License
- **Local Model (`gpt-oss:20b`)** — Apache License 2.0

## 3. Data Sources & Usage Terms
- **SEC EDGAR REST API (`data.sec.gov` — 10-K/10-Q XBRL, Submissions, Form 4, 13F)**: U.S. Federal Government works in the public domain (`17 U.S.C. § 105`). Accessed strictly under SEC Fair Access rules (`User-Agent` header + `<= 8 req/sec` throttle).
- **FRED® API (`api.stlouisfed.org`)**: Free official API key used exclusively for U.S. Government public-domain economic series (`DGS10`, `DGS2`, `T10Y2Y`, `FEDFUNDS`, `CPIAUCSL`, `UNRATE`). Series with third-party copyrights are not redistributed.
- **Stooq CSV (`stooq.com`) & Yahoo Finance Chart/RSS Feeds**: Used strictly for personal, non-commercial research within Cortex (`is_delayed=True`, non-redistributable fallback).

## 4. Phase 3 On-Demand Charting Library
- **TradingView Lightweight Charts™ (`tradingview/lightweight-charts`)** — Apache License 2.0.
  > Copyright © TradingView, Inc. Licensed under the Apache License, Version 2.0. Attribution link (`https://www.tradingview.com/`) is preserved wherever rendered.
