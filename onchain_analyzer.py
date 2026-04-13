#!/usr/bin/env python3
"""
Web3 On-Chain Token Analyzer & Visualizer
==========================================
Fetches on-chain data for Web3 tokens from public APIs (CoinGecko, DeFiLlama,
Etherscan-compatible) and generates actionable charts + an HTML dashboard.

Data sources used (all free, no API key required by default):
  • CoinGecko public API  — price, volume, market cap, OHLC, community stats
  • DeFiLlama API         — TVL history per protocol
  • Etherscan API         — on-chain tx count, holder proxy (optional key)

Usage:
    # Analyze a preset list of tokens
    python onchain_analyzer.py --tokens bitcoin ethereum helium filecoin

    # Analyze with a custom list + DeFiLlama TVL + output folder
    python onchain_analyzer.py --tokens uniswap aave curve-dao-token \\
        --tvl uniswap aave curve \\
        --output reports/defi_report

    # Include Etherscan on-chain tx data (optional)
    python onchain_analyzer.py --tokens ethereum \\
        --etherscan-key YOUR_KEY \\
        --eth-contracts 0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2

    # Export data as CSV + PNG charts (no HTML dashboard)
    python onchain_analyzer.py --tokens bitcoin solana --format csv
"""

import argparse
import json
import csv
import os
import sys
import time
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

import requests
import matplotlib
matplotlib.use("Agg")           # headless — no display needed
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.gridspec import GridSpec
import matplotlib.ticker as mticker

# ──────────────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

# ── Palette ───────────────────────────────────────────────────────────────────
COLORS = [
    "#00D4FF", "#FF6B35", "#7FFF00", "#FF4DC4",
    "#FFD700", "#A78BFA", "#34D399", "#F87171",
]
BG      = "#0D1117"
PANEL   = "#161B22"
GRID    = "#21262D"
TEXT    = "#E6EDF3"
ACCENT  = "#58A6FF"


# ──────────────────────────────────────────────────────────────────────────────
# HTTP helper
# ──────────────────────────────────────────────────────────────────────────────
class RateLimitedSession:
    def __init__(self, delay: float = 1.2):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "web3-onchain-analyzer/1.0"
        self.delay = delay
        self._last = 0.0

    def get(self, url: str, params: dict = None, retries: int = 3) -> Optional[dict | list]:
        elapsed = time.time() - self._last
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        for attempt in range(retries):
            try:
                r = self.session.get(url, params=params, timeout=20)
                self._last = time.time()
                if r.status_code == 429:
                    wait = int(r.headers.get("Retry-After", 60))
                    log.warning("Rate limited — sleeping %ds", wait)
                    time.sleep(wait)
                    continue
                if r.status_code == 404:
                    return None
                r.raise_for_status()
                return r.json()
            except requests.RequestException as exc:
                log.warning("Attempt %d/%d failed: %s", attempt + 1, retries, exc)
                time.sleep(2 ** attempt)
        return None


# ──────────────────────────────────────────────────────────────────────────────
# Data fetchers
# ──────────────────────────────────────────────────────────────────────────────
class CoinGeckoFetcher:
    BASE = "https://api.coingecko.com/api/v3"

    def __init__(self, http: RateLimitedSession):
        self.http = http

    def coin_info(self, coin_id: str) -> Optional[dict]:
        return self.http.get(f"{self.BASE}/coins/{coin_id}", {
            "localization": "false",
            "tickers": "false",
            "community_data": "true",
            "developer_data": "true",
        })

    def market_chart(self, coin_id: str, days: int = 90) -> Optional[dict]:
        return self.http.get(f"{self.BASE}/coins/{coin_id}/market_chart", {
            "vs_currency": "usd",
            "days": days,
            "interval": "daily",
        })

    def ohlc(self, coin_id: str, days: int = 30) -> Optional[list]:
        return self.http.get(f"{self.BASE}/coins/{coin_id}/ohlc", {
            "vs_currency": "usd",
            "days": days,
        })

    def search(self, query: str) -> Optional[dict]:
        return self.http.get(f"{self.BASE}/search", {"query": query})


class DeFiLlamaFetcher:
    BASE = "https://api.llama.fi"

    def __init__(self, http: RateLimitedSession):
        self.http = http

    def tvl_history(self, protocol_slug: str) -> Optional[dict]:
        return self.http.get(f"{self.BASE}/protocol/{protocol_slug}")

    def global_tvl(self) -> Optional[list]:
        return self.http.get(f"{self.BASE}/v2/historicalChainTvl")


class EtherscanFetcher:
    BASE = "https://api.etherscan.io/api"

    def __init__(self, http: RateLimitedSession, api_key: str = "YourApiKeyToken"):
        self.http = http
        self.key = api_key

    def tx_count(self, address: str, days: int = 30) -> int:
        start = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
        data = self.http.get(self.BASE, {
            "module": "account",
            "action": "txlist",
            "address": address,
            "startblock": 0,
            "endblock": 99999999,
            "sort": "desc",
            "apikey": self.key,
        })
        if not data or data.get("status") != "1":
            return 0
        txs = data.get("result", [])
        return sum(1 for tx in txs if int(tx.get("timeStamp", 0)) >= start)


# ──────────────────────────────────────────────────────────────────────────────
# Token record
# ──────────────────────────────────────────────────────────────────────────────
class TokenData:
    def __init__(self, coin_id: str):
        self.coin_id        = coin_id
        self.name           = coin_id
        self.symbol         = ""
        self.price_usd      = 0.0
        self.market_cap     = 0.0
        self.volume_24h     = 0.0
        self.change_24h     = 0.0
        self.change_7d      = 0.0
        self.ath            = 0.0
        self.ath_change_pct = 0.0
        self.circulating    = 0.0
        self.total_supply   = 0.0
        self.twitter_followers = 0
        self.reddit_subs    = 0
        self.github_stars   = 0
        self.github_commits = 0

        # Time-series  [(datetime, value), …]
        self.prices:      list[tuple] = []
        self.volumes:     list[tuple] = []
        self.market_caps: list[tuple] = []
        self.tvl_history: list[tuple] = []  # DeFiLlama
        self.ohlc:        list[dict]  = []  # {t, o, h, l, c}

        self.errors: list[str] = []

    def populate_from_info(self, info: dict):
        self.name   = info.get("name", self.coin_id)
        self.symbol = info.get("symbol", "").upper()
        mkt = info.get("market_data", {})
        self.price_usd      = mkt.get("current_price", {}).get("usd", 0)
        self.market_cap     = mkt.get("market_cap", {}).get("usd", 0)
        self.volume_24h     = mkt.get("total_volume", {}).get("usd", 0)
        self.change_24h     = mkt.get("price_change_percentage_24h") or 0
        self.change_7d      = mkt.get("price_change_percentage_7d") or 0
        self.ath            = mkt.get("ath", {}).get("usd", 0)
        self.ath_change_pct = mkt.get("ath_change_percentage", {}).get("usd", 0) or 0
        self.circulating    = mkt.get("circulating_supply") or 0
        self.total_supply   = mkt.get("total_supply") or 0
        comm = info.get("community_data", {})
        self.twitter_followers = comm.get("twitter_followers") or 0
        self.reddit_subs       = comm.get("reddit_subscribers") or 0
        dev = info.get("developer_data", {})
        self.github_stars   = dev.get("stars") or 0
        self.github_commits = dev.get("commit_count_4_weeks") or 0

    def populate_from_chart(self, chart: dict):
        def _parse(series):
            return [(datetime.fromtimestamp(p[0] / 1000, tz=timezone.utc), p[1]) for p in series]
        self.prices      = _parse(chart.get("prices", []))
        self.volumes     = _parse(chart.get("total_volumes", []))
        self.market_caps = _parse(chart.get("market_caps", []))

    def populate_ohlc(self, raw: list):
        self.ohlc = [
            {"t": datetime.fromtimestamp(r[0] / 1000, tz=timezone.utc),
             "o": r[1], "h": r[2], "l": r[3], "c": r[4]}
            for r in raw
        ]

    def populate_tvl(self, protocol_data: dict):
        tvl_series = protocol_data.get("tvl", [])
        self.tvl_history = [
            (datetime.fromtimestamp(p["date"], tz=timezone.utc), p["totalLiquidityUSD"])
            for p in tvl_series
        ][-90:]  # last 90 days


# ──────────────────────────────────────────────────────────────────────────────
# Charting
# ──────────────────────────────────────────────────────────────────────────────
def _style_axes(ax, title: str = ""):
    ax.set_facecolor(PANEL)
    ax.tick_params(colors=TEXT, labelsize=8)
    ax.xaxis.label.set_color(TEXT)
    ax.yaxis.label.set_color(TEXT)
    for spine in ax.spines.values():
        spine.set_edgecolor(GRID)
    ax.grid(True, color=GRID, linewidth=0.5, linestyle="--", alpha=0.7)
    if title:
        ax.set_title(title, color=TEXT, fontsize=10, fontweight="bold", pad=8)


def fmt_price(ax):
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(
        lambda x, _: f"${x:,.4f}" if x < 1 else f"${x:,.2f}"
    ))


def fmt_usd_large(ax):
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(
        lambda x, _: f"${x/1e9:.2f}B" if x >= 1e9
        else (f"${x/1e6:.1f}M" if x >= 1e6 else f"${x:,.0f}")
    ))


def plot_price_comparison(tokens: list["TokenData"], out_path: str):
    fig, ax = plt.subplots(figsize=(13, 5), facecolor=BG)
    _style_axes(ax, "Price (USD) — 90-Day Normalized")
    for i, t in enumerate(tokens):
        if not t.prices:
            continue
        dates = [p[0] for p in t.prices]
        prices = [p[1] for p in t.prices]
        if not prices or prices[0] == 0:
            continue
        normalized = [p / prices[0] * 100 for p in prices]
        ax.plot(dates, normalized, color=COLORS[i % len(COLORS)],
                linewidth=1.8, label=f"{t.symbol} ({t.name})")
    ax.axhline(100, color=GRID, linewidth=0.8, linestyle=":")
    ax.set_ylabel("Normalized Price (base=100)", color=TEXT, fontsize=9)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(interval=2))
    plt.xticks(rotation=30)
    ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TEXT, fontsize=8)
    plt.tight_layout()
    plt.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=BG)
    plt.close()
    log.info("Chart saved → %s", out_path)


def plot_volume(tokens: list["TokenData"], out_path: str):
    fig, ax = plt.subplots(figsize=(13, 4), facecolor=BG)
    _style_axes(ax, "Daily Trading Volume (USD)")
    for i, t in enumerate(tokens):
        if not t.volumes:
            continue
        dates  = [v[0] for v in t.volumes]
        vols   = [v[1] for v in t.volumes]
        ax.fill_between(dates, vols, alpha=0.25, color=COLORS[i % len(COLORS)])
        ax.plot(dates, vols, color=COLORS[i % len(COLORS)],
                linewidth=1.2, label=t.symbol)
    fmt_usd_large(ax)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(interval=2))
    plt.xticks(rotation=30)
    ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TEXT, fontsize=8)
    plt.tight_layout()
    plt.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=BG)
    plt.close()
    log.info("Chart saved → %s", out_path)


def plot_market_cap_bar(tokens: list["TokenData"], out_path: str):
    valid = [t for t in tokens if t.market_cap > 0]
    if not valid:
        return
    valid.sort(key=lambda t: t.market_cap, reverse=True)
    names  = [t.symbol or t.coin_id for t in valid]
    mcaps  = [t.market_cap for t in valid]
    colors = [COLORS[i % len(COLORS)] for i in range(len(valid))]

    fig, ax = plt.subplots(figsize=(max(8, len(valid) * 1.4), 5), facecolor=BG)
    _style_axes(ax, "Market Capitalization (USD)")
    bars = ax.bar(names, mcaps, color=colors, edgecolor=BG, linewidth=0.5)
    for bar, val in zip(bars, mcaps):
        label = f"${val/1e9:.2f}B" if val >= 1e9 else f"${val/1e6:.0f}M"
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() * 1.01,
                label, ha="center", va="bottom", color=TEXT, fontsize=8)
    fmt_usd_large(ax)
    ax.tick_params(axis="x", labelsize=9)
    plt.tight_layout()
    plt.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=BG)
    plt.close()
    log.info("Chart saved → %s", out_path)


def plot_change_heatmap(tokens: list["TokenData"], out_path: str):
    valid = [t for t in tokens if t.price_usd > 0]
    if not valid:
        return
    labels   = [t.symbol or t.coin_id for t in valid]
    change24 = [t.change_24h for t in valid]
    change7  = [t.change_7d  for t in valid]
    ath_chg  = [t.ath_change_pct for t in valid]

    import numpy as np
    data = np.array([change24, change7, ath_chg])
    rows = ["24h %", "7d %", "ATH %"]

    fig, ax = plt.subplots(figsize=(max(8, len(valid) * 1.2), 3.5), facecolor=BG)
    ax.set_facecolor(PANEL)
    im = ax.imshow(data, cmap="RdYlGn", aspect="auto",
                   vmin=-max(30, abs(data).max()), vmax=max(30, abs(data).max()))
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, color=TEXT, fontsize=9)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels(rows, color=TEXT, fontsize=9)
    for i in range(len(rows)):
        for j in range(len(labels)):
            val = data[i, j]
            ax.text(j, i, f"{val:+.1f}%", ha="center", va="center",
                    color="white" if abs(val) > 20 else "black", fontsize=8, fontweight="bold")
    ax.set_title("Price Change Heatmap", color=TEXT, fontsize=10, fontweight="bold", pad=8)
    plt.colorbar(im, ax=ax).ax.yaxis.set_tick_params(color=TEXT)
    plt.tight_layout()
    plt.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=BG)
    plt.close()
    log.info("Chart saved → %s", out_path)


def plot_tvl(tokens: list["TokenData"], out_path: str):
    has_tvl = [t for t in tokens if t.tvl_history]
    if not has_tvl:
        return
    fig, ax = plt.subplots(figsize=(13, 4), facecolor=BG)
    _style_axes(ax, "Total Value Locked — DeFiLlama (USD)")
    for i, t in enumerate(has_tvl):
        dates = [p[0] for p in t.tvl_history]
        vals  = [p[1] for p in t.tvl_history]
        ax.fill_between(dates, vals, alpha=0.2, color=COLORS[i % len(COLORS)])
        ax.plot(dates, vals, color=COLORS[i % len(COLORS)],
                linewidth=1.8, label=t.name)
    fmt_usd_large(ax)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(interval=2))
    plt.xticks(rotation=30)
    ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TEXT, fontsize=8)
    plt.tight_layout()
    plt.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=BG)
    plt.close()
    log.info("TVL chart saved → %s", out_path)


def plot_community(tokens: list["TokenData"], out_path: str):
    valid = [t for t in tokens if t.twitter_followers + t.reddit_subs > 0]
    if not valid:
        return
    import numpy as np
    x = np.arange(len(valid))
    w = 0.35
    tw = [t.twitter_followers for t in valid]
    rd = [t.reddit_subs       for t in valid]
    labels = [t.symbol or t.coin_id for t in valid]

    fig, ax = plt.subplots(figsize=(max(8, len(valid) * 1.3), 4.5), facecolor=BG)
    _style_axes(ax, "Community Size (Twitter & Reddit)")
    ax.bar(x - w/2, tw, w, label="Twitter Followers", color=COLORS[0], edgecolor=BG)
    ax.bar(x + w/2, rd, w, label="Reddit Subscribers", color=COLORS[3], edgecolor=BG)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, color=TEXT, fontsize=9)
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(
        lambda v, _: f"{v/1e6:.1f}M" if v >= 1e6 else f"{v/1e3:.0f}K"
    ))
    ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TEXT, fontsize=8)
    plt.tight_layout()
    plt.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=BG)
    plt.close()
    log.info("Community chart saved → %s", out_path)


# ──────────────────────────────────────────────────────────────────────────────
# HTML Dashboard
# ──────────────────────────────────────────────────────────────────────────────
def _fmt(val, prefix="$", suffix="", decimals=2):
    if val == 0:
        return "—"
    if abs(val) >= 1e9:
        return f"{prefix}{val/1e9:.2f}B{suffix}"
    if abs(val) >= 1e6:
        return f"{prefix}{val/1e6:.2f}M{suffix}"
    return f"{prefix}{val:,.{decimals}f}{suffix}"


def generate_dashboard(tokens: list["TokenData"], charts: dict[str, str], out_path: str):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    def card(t: "TokenData", idx: int) -> str:
        color = COLORS[idx % len(COLORS)]
        ch24  = t.change_24h
        chcls = "pos" if ch24 >= 0 else "neg"
        return f"""
        <div class="card" style="border-top:3px solid {color}">
          <div class="card-header">
            <span class="sym" style="color:{color}">{t.symbol}</span>
            <span class="name">{t.name}</span>
          </div>
          <div class="metric"><span>Price</span><strong>{_fmt(t.price_usd)}</strong></div>
          <div class="metric"><span>24h Change</span>
            <strong class="{chcls}">{ch24:+.2f}%</strong></div>
          <div class="metric"><span>7d Change</span>
            <strong class="{'pos' if t.change_7d>=0 else 'neg'}">{t.change_7d:+.2f}%</strong></div>
          <div class="metric"><span>Market Cap</span><strong>{_fmt(t.market_cap)}</strong></div>
          <div class="metric"><span>24h Volume</span><strong>{_fmt(t.volume_24h)}</strong></div>
          <div class="metric"><span>ATH</span><strong>{_fmt(t.ath)}</strong></div>
          <div class="metric"><span>ATH Distance</span>
            <strong class="neg">{t.ath_change_pct:.1f}%</strong></div>
          <div class="metric"><span>Twitter</span>
            <strong>{t.twitter_followers:,}</strong></div>
          <div class="metric"><span>GitHub Commits (4w)</span>
            <strong>{t.github_commits:,}</strong></div>
        </div>"""

    cards_html = "".join(card(t, i) for i, t in enumerate(tokens))

    def img_section(label: str, key: str) -> str:
        path = charts.get(key)
        if not path or not os.path.exists(path):
            return ""
        # Use relative path from dashboard HTML file
        rel = os.path.relpath(path, os.path.dirname(out_path))
        return f"""
        <section>
          <h2>{label}</h2>
          <img src="{rel}" alt="{label}" loading="lazy">
        </section>"""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Web3 On-Chain Dashboard — {ts}</title>
<style>
  :root {{
    --bg:#0D1117; --panel:#161B22; --grid:#21262D;
    --text:#E6EDF3; --sub:#8B949E; --accent:#58A6FF;
    --pos:#3FB950; --neg:#F85149;
  }}
  * {{ box-sizing:border-box; margin:0; padding:0 }}
  body {{ background:var(--bg); color:var(--text); font-family:'Segoe UI',system-ui,sans-serif;
          font-size:14px; padding:24px }}
  h1 {{ font-size:22px; color:var(--accent); margin-bottom:4px }}
  .ts {{ color:var(--sub); font-size:12px; margin-bottom:28px }}
  .cards {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:16px;
             margin-bottom:36px }}
  .card {{ background:var(--panel); border-radius:8px; padding:16px }}
  .card-header {{ display:flex; align-items:baseline; gap:8px; margin-bottom:12px }}
  .sym {{ font-size:18px; font-weight:700 }}
  .name {{ color:var(--sub); font-size:12px }}
  .metric {{ display:flex; justify-content:space-between; padding:4px 0;
              border-bottom:1px solid var(--grid); font-size:12px }}
  .metric span {{ color:var(--sub) }}
  .pos {{ color:var(--pos) }} .neg {{ color:var(--neg) }}
  section {{ margin-bottom:40px }}
  h2 {{ font-size:15px; color:var(--accent); margin-bottom:12px;
        padding-bottom:6px; border-bottom:1px solid var(--grid) }}
  img {{ max-width:100%; border-radius:6px; border:1px solid var(--grid) }}
  footer {{ color:var(--sub); font-size:11px; text-align:center; margin-top:40px }}
</style>
</head>
<body>
<h1>⛓ Web3 On-Chain Dashboard</h1>
<p class="ts">Generated {ts} · {len(tokens)} tokens analyzed</p>
<div class="cards">{cards_html}</div>
{img_section("Price Performance (Normalized)", "price_comparison")}
{img_section("Price Change Heatmap", "heatmap")}
{img_section("Market Capitalization", "market_cap")}
{img_section("Daily Trading Volume", "volume")}
{img_section("Total Value Locked (DeFiLlama)", "tvl")}
{img_section("Community Size", "community")}
<footer>Data: CoinGecko · DeFiLlama · Generated by web3-onchain-analyzer</footer>
</body>
</html>"""

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    log.info("Dashboard → %s", out_path)


# ──────────────────────────────────────────────────────────────────────────────
# CSV / JSON export
# ──────────────────────────────────────────────────────────────────────────────
def export_summary_csv(tokens: list["TokenData"], path: str):
    fields = [
        "coin_id","name","symbol","price_usd","market_cap","volume_24h",
        "change_24h","change_7d","ath","ath_change_pct","circulating_supply",
        "total_supply","twitter_followers","reddit_subs","github_stars",
        "github_commits_4w","tvl_data_points",
    ]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for t in tokens:
            w.writerow({
                "coin_id": t.coin_id, "name": t.name, "symbol": t.symbol,
                "price_usd": t.price_usd, "market_cap": t.market_cap,
                "volume_24h": t.volume_24h, "change_24h": t.change_24h,
                "change_7d": t.change_7d, "ath": t.ath,
                "ath_change_pct": t.ath_change_pct,
                "circulating_supply": t.circulating, "total_supply": t.total_supply,
                "twitter_followers": t.twitter_followers,
                "reddit_subs": t.reddit_subs,
                "github_stars": t.github_stars,
                "github_commits_4w": t.github_commits,
                "tvl_data_points": len(t.tvl_history),
            })
    log.info("CSV → %s", path)


def export_price_series_csv(tokens: list["TokenData"], folder: str):
    for t in tokens:
        if not t.prices:
            continue
        path = os.path.join(folder, f"{t.coin_id}_prices.csv")
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["date", "price_usd", "volume_usd", "market_cap_usd"])
            price_map  = {p[0]: p[1] for p in t.prices}
            volume_map = {v[0]: v[1] for v in t.volumes}
            mcap_map   = {m[0]: m[1] for m in t.market_caps}
            for dt in sorted(price_map):
                w.writerow([
                    dt.date(), price_map.get(dt, ""),
                    volume_map.get(dt, ""), mcap_map.get(dt, ""),
                ])
        log.info("Price CSV → %s", path)


# ──────────────────────────────────────────────────────────────────────────────
# Orchestrator
# ──────────────────────────────────────────────────────────────────────────────
class OnChainAnalyzer:
    def __init__(self, delay: float = 1.4,
                 etherscan_key: Optional[str] = None):
        self.http      = RateLimitedSession(delay)
        self.cg        = CoinGeckoFetcher(self.http)
        self.llama     = DeFiLlamaFetcher(self.http)
        self.etherscan = EtherscanFetcher(self.http, etherscan_key or "YourApiKeyToken")

    def fetch_token(self, coin_id: str, days: int = 90) -> TokenData:
        log.info("Fetching  %s …", coin_id)
        token = TokenData(coin_id)

        info = self.cg.coin_info(coin_id)
        if info:
            token.populate_from_info(info)
        else:
            token.errors.append(f"CoinGecko info not found for '{coin_id}'")
            log.warning("  ✗  %s — not found on CoinGecko", coin_id)
            return token

        chart = self.cg.market_chart(coin_id, days=days)
        if chart:
            token.populate_from_chart(chart)

        ohlc = self.cg.ohlc(coin_id, days=min(days, 30))
        if ohlc:
            token.populate_ohlc(ohlc)

        log.info("  ✓  %-20s  $%-12.4f  mcap=%s",
                 token.symbol, token.price_usd, _fmt(token.market_cap))
        return token

    def fetch_tvl(self, token: TokenData, protocol_slug: str):
        log.info("Fetching TVL  %s / %s …", token.coin_id, protocol_slug)
        data = self.llama.tvl_history(protocol_slug)
        if data:
            token.populate_tvl(data)
            log.info("  ✓  TVL data points: %d", len(token.tvl_history))
        else:
            log.warning("  ✗  TVL not found for slug '%s'", protocol_slug)

    def run(self, coin_ids: list[str],
            tvl_map: dict[str, str] = None,
            eth_contracts: dict[str, str] = None,
            days: int = 90,
            output_dir: str = "web3_report",
            fmt: str = "html") -> list[TokenData]:

        Path(output_dir).mkdir(parents=True, exist_ok=True)
        tokens = [self.fetch_token(cid, days) for cid in coin_ids]

        # TVL enrichment
        if tvl_map:
            for cid, slug in tvl_map.items():
                match = next((t for t in tokens if t.coin_id == cid), None)
                if match:
                    self.fetch_tvl(match, slug)

        # Etherscan enrichment
        if eth_contracts:
            for cid, addr in eth_contracts.items():
                match = next((t for t in tokens if t.coin_id == cid), None)
                if match:
                    count = self.etherscan.tx_count(addr)
                    log.info("  ✓  %s  on-chain txs (30d): %d", cid, count)

        # ── Charts ────────────────────────────────────────────────────────────
        charts = {}
        valid = [t for t in tokens if t.prices]

        if valid:
            p = os.path.join(output_dir, "chart_price_comparison.png")
            plot_price_comparison(valid, p);  charts["price_comparison"] = p

            p = os.path.join(output_dir, "chart_volume.png")
            plot_volume(valid, p);            charts["volume"] = p

        p = os.path.join(output_dir, "chart_market_cap.png")
        plot_market_cap_bar(tokens, p);       charts["market_cap"] = p

        p = os.path.join(output_dir, "chart_heatmap.png")
        plot_change_heatmap(tokens, p);       charts["heatmap"] = p

        p = os.path.join(output_dir, "chart_tvl.png")
        plot_tvl(tokens, p);                  charts["tvl"] = p

        p = os.path.join(output_dir, "chart_community.png")
        plot_community(tokens, p);            charts["community"] = p

        # ── Exports ───────────────────────────────────────────────────────────
        if fmt in ("html", "both"):
            generate_dashboard(tokens, charts,
                               os.path.join(output_dir, "dashboard.html"))

        if fmt in ("csv", "both"):
            export_summary_csv(tokens, os.path.join(output_dir, "summary.csv"))
            export_price_series_csv(tokens, output_dir)

        # Always save raw JSON
        with open(os.path.join(output_dir, "raw_data.json"), "w") as f:
            json.dump([{
                "coin_id": t.coin_id, "name": t.name, "symbol": t.symbol,
                "price_usd": t.price_usd, "market_cap": t.market_cap,
                "volume_24h": t.volume_24h, "change_24h": t.change_24h,
                "change_7d": t.change_7d, "ath": t.ath,
                "twitter_followers": t.twitter_followers,
                "github_commits_4w": t.github_commits,
                "tvl_data_points": len(t.tvl_history),
                "price_series_length": len(t.prices),
                "errors": t.errors,
            } for t in tokens], f, indent=2)

        log.info("\n✅  Report ready in: %s/", output_dir)
        return tokens


# ──────────────────────────────────────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────────────────────────────────────
def build_parser():
    p = argparse.ArgumentParser(
        description="Fetch & visualize on-chain data for Web3 tokens.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--tokens", "-t", nargs="+", required=True,
                   metavar="COIN_ID",
                   help="CoinGecko coin IDs (e.g. bitcoin ethereum helium)")
    p.add_argument("--tvl", nargs="+", metavar="SLUG",
                   help="DeFiLlama protocol slugs aligned 1:1 with --tokens")
    p.add_argument("--eth-contracts", nargs="+", metavar="ADDR",
                   help="Etherscan contract addresses aligned 1:1 with --tokens")
    p.add_argument("--etherscan-key", metavar="KEY",
                   help="Etherscan API key (free at etherscan.io)")
    p.add_argument("--days", type=int, default=90,
                   help="History window in days (default 90)")
    p.add_argument("--output", "-o", default="web3_report",
                   help="Output directory (default: web3_report)")
    p.add_argument("--format", "-f", choices=["html", "csv", "both"], default="html",
                   help="Output format (default: html)")
    p.add_argument("--delay", type=float, default=1.4,
                   help="Seconds between API calls (default 1.4)")
    return p


def main():
    args = build_parser().parse_args()

    tvl_map = {}
    if args.tvl:
        for coin_id, slug in zip(args.tokens, args.tvl):
            tvl_map[coin_id] = slug

    eth_map = {}
    if args.eth_contracts:
        for coin_id, addr in zip(args.tokens, args.eth_contracts):
            eth_map[coin_id] = addr

    analyzer = OnChainAnalyzer(
        delay=args.delay,
        etherscan_key=args.etherscan_key,
    )
    analyzer.run(
        coin_ids=args.tokens,
        tvl_map=tvl_map or None,
        eth_contracts=eth_map or None,
        days=args.days,
        output_dir=args.output,
        fmt=args.format,
    )


if __name__ == "__main__":
    main()
