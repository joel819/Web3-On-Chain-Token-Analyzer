# Web3 On-Chain Token Analyzer & Visualizer

A Python automation tool that fetches live on-chain data for any set of Web3 tokens and generates an interactive HTML dashboard + publication-ready charts — no paid API keys required.

---

## Features

| Capability | Source |
|---|---|
| 💰 **Price, volume, market cap** (90-day history) | CoinGecko |
| 📈 **Normalized price comparison chart** | CoinGecko |
| 🔥 **Price change heatmap** (24h / 7d / ATH%) | CoinGecko |
| 🏦 **Total Value Locked history** | DeFiLlama |
| 👥 **Community stats** (Twitter, Reddit) | CoinGecko |
| 🛠️ **Developer activity** (GitHub commits 4w) | CoinGecko |
| ⛓️ **On-chain tx count** (optional) | Etherscan |
| 📊 **HTML dashboard** with all charts embedded | — |
| 📁 **CSV + JSON export** | — |

---

## Installation

**Requirements:** Python 3.10+

```bash
git clone https://github.com/YOUR_USERNAME/web3-onchain-analyzer.git
cd web3-onchain-analyzer
pip install -r requirements.txt
```

---

## Quick Start

```bash
# Analyze 4 tokens — outputs dashboard.html + PNG charts in web3_report/
python onchain_analyzer.py --tokens bitcoin ethereum helium filecoin

# DeFi tokens + TVL from DeFiLlama
python onchain_analyzer.py \
    --tokens uniswap aave curve-dao-token \
    --tvl uniswap aave curve \
    --output reports/defi

# DePIN tokens
python onchain_analyzer.py \
    --tokens helium-iot iotex render-token hivemapper \
    --output reports/depin

# Export CSV + charts only (no HTML)
python onchain_analyzer.py --tokens bitcoin solana --format csv

# Full pipeline: HTML + CSV + Etherscan on-chain data
python onchain_analyzer.py \
    --tokens ethereum \
    --eth-contracts 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2 \
    --etherscan-key YOUR_FREE_KEY \
    --format both \
    --output reports/eth_full
```

---

## CLI Reference

```
usage: onchain_analyzer.py [-h] --tokens COIN_ID [COIN_ID ...]
                            [--tvl SLUG [SLUG ...]]
                            [--eth-contracts ADDR [ADDR ...]]
                            [--etherscan-key KEY]
                            [--days N] [--output DIR]
                            [--format {html,csv,both}]
                            [--delay SECONDS]

Required:
  --tokens COIN_ID ...      CoinGecko coin IDs (see coingecko.com/coins/list)

Optional:
  --tvl SLUG ...            DeFiLlama slugs, 1:1 aligned with --tokens
  --eth-contracts ADDR ...  Etherscan contract addresses, 1:1 with --tokens
  --etherscan-key KEY       Free key from etherscan.io (needed for tx counts)
  --days N                  History window in days (default: 90)
  --output DIR              Output folder (default: web3_report)
  --format {html,csv,both}  Output format (default: html)
  --delay SECONDS           Pause between API calls (default: 1.4)
```

---

## Output Files

```
web3_report/
├── dashboard.html              ← Open in browser — full interactive report
├── raw_data.json               ← Always generated — machine-readable summary
├── summary.csv                 ← Token metrics table (--format csv/both)
├── bitcoin_prices.csv          ← Daily OHLCV per token (--format csv/both)
├── chart_price_comparison.png  ← Normalized 90-day price chart
├── chart_volume.png            ← Daily trading volume
├── chart_market_cap.png        ← Market cap bar chart
├── chart_heatmap.png           ← 24h / 7d / ATH% change heatmap
├── chart_tvl.png               ← TVL history (if --tvl used)
└── chart_community.png         ← Twitter + Reddit followers
```

---

## Charts Explained

### Normalized Price Comparison
All tokens rebased to 100 at the start of the window. Shows relative performance regardless of price magnitude — useful for comparing a $0.01 token to Bitcoin directly.

### Price Change Heatmap
Red-to-green grid showing 24h%, 7d%, and ATH drawdown for every token at a glance.

### TVL History (DeFiLlama)
Only populated when `--tvl` slugs are provided. Find slugs at [defillama.com](https://defillama.com) — the slug is the last part of the URL (e.g. `defillama.com/protocol/uniswap` → slug is `uniswap`).

---

## Data Sources & Rate Limits

| API | Auth | Limit |
|---|---|---|
| CoinGecko (free tier) | None | ~30 req/min |
| DeFiLlama | None | Generous |
| Etherscan | Free key | 5 req/sec |

The `--delay` flag (default 1.4s) keeps you within CoinGecko's free tier. Each token uses ~3 API calls.

---

## Finding Coin IDs

CoinGecko coin IDs are lowercase slugs:
- Bitcoin → `bitcoin`
- Ethereum → `ethereum`
- Helium → `helium` (HNT) or `helium-iot` (IOT)
- Render → `render-token`
- IoTeX → `iotex`
- Filecoin → `filecoin`

Browse all IDs: `https://api.coingecko.com/api/v3/coins/list`

---

## Example Preset Groups

```bash
# Top DePIN tokens
python onchain_analyzer.py \
    --tokens helium-iot iotex render-token hivemapper dimo \
    --output reports/depin_overview

# Top DeFi protocols
python onchain_analyzer.py \
    --tokens uniswap aave curve-dao-token maker lido-dao \
    --tvl uniswap aave curve makerdao lido \
    --output reports/defi_overview

# Layer 1 comparison
python onchain_analyzer.py \
    --tokens bitcoin ethereum solana avalanche-2 near \
    --days 180 \
    --output reports/l1_comparison
```

---

## License

MIT
