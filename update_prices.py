"""
Daily Weekday 4:25-4:30 PM IST Market & Regime Updater
India Solar Intelligence Terminal (Phase 1)

Fetches daily closes via yfinance for all companies in data/companies.json
plus Nifty 500 (^CRSLDX), computes returns, drawdowns, 50/200-DMA breadth,
Equal-Weight & Price-Normalized Custom Solar Index, and writes deterministic
threshold-based Desk Alerts to data/desk_alerts.json.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
COMPANIES_FILE = DATA_DIR / "companies.json"
PRICES_OUT = DATA_DIR / "prices_daily.json"
ALERTS_OUT = DATA_DIR / "desk_alerts.json"

BENCHMARK_TICKER = "^CRSLDX"  # Nifty 500
IST = timezone(timedelta(hours=5, minutes=30))


def pct_return(series: pd.Series, lookback: int) -> float | None:
    s = series.dropna()
    if len(s) <= lookback:
        return None
    prev = float(s.iloc[-(lookback + 1)])
    curr = float(s.iloc[-1])
    if prev == 0:
        return None
    return round((curr / prev - 1.0) * 100.0, 2)


def ytd_return(series: pd.Series) -> float | None:
    s = series.dropna()
    if s.empty:
        return None
    curr_year = s.index[-1].year
    prev_year = s[s.index.year < curr_year]
    if prev_year.empty:
        return round((float(s.iloc[-1]) / float(s.iloc[0]) - 1.0) * 100.0, 2)
    return round((float(s.iloc[-1]) / float(prev_year.iloc[-1]) - 1.0) * 100.0, 2)


def main() -> None:
    companies = json.loads(COMPANIES_FILE.read_text(encoding="utf-8"))
    tickers = [c["ticker_yf"] for c in companies] + [BENCHMARK_TICKER]

    print(f"Fetching 2Y daily data for {len(tickers)} tickers...")
    raw = yf.download(
        tickers=tickers,
        period="2y",
        interval="1d",
        auto_adjust=True,
        group_by="ticker",
        progress=False,
        threads=True,
    )

    def get_close(t: str) -> pd.Series:
        try:
            if isinstance(raw.columns, pd.MultiIndex):
                if t in raw.columns.get_level_values(0):
                    return raw[t]["Close"].dropna()
            elif "Close" in raw.columns:
                return raw["Close"].dropna()
        except Exception:
            pass
        return pd.Series(dtype=float)

    def get_vol(t: str) -> pd.Series:
        try:
            if isinstance(raw.columns, pd.MultiIndex):
                if t in raw.columns.get_level_values(0):
                    return raw[t]["Volume"].dropna()
            elif "Volume" in raw.columns:
                return raw["Volume"].dropna()
        except Exception:
            pass
        return pd.Series(dtype=float)

    stocks_out = []
    close_df = pd.DataFrame()
    above_50 = 0
    above_200 = 0
    dma50_count = 0
    dma200_count = 0
    alerts = []

    for c in companies:
        t = c["ticker_yf"]
        close = get_close(t)
        vol = get_vol(t)
        if close.empty:
            stocks_out.append({**c, "status": "NO_DATA"})
            continue

        close_df[c["id"]] = close
        last_close = round(float(close.iloc[-1]), 2)
        hi_52w = round(float(close.tail(252).max()), 2)
        lo_52w = round(float(close.tail(252).min()), 2)
        dd_52w = round((last_close / hi_52w - 1.0) * 100.0, 2) if hi_52w else None

        dma50 = float(close.tail(50).mean()) if len(close) >= 50 else None
        dma200 = float(close.tail(200).mean()) if len(close) >= 200 else None
        is_above_50 = (last_close > dma50) if dma50 is not None else None
        is_above_200 = (last_close > dma200) if dma200 is not None else None

        if is_above_50 is not None:
            dma50_count += 1
            above_50 += int(is_above_50)
        if is_above_200 is not None:
            dma200_count += 1
            above_200 += int(is_above_200)

        ret_1d = pct_return(close, 1)
        ret_1w = pct_return(close, 5)
        ret_1m = pct_return(close, 21)
        ret_3m = pct_return(close, 63)
        ret_6m = pct_return(close, 126)
        ret_1y = pct_return(close, 252)
        ret_ytd = ytd_return(close)

        vol_ratio = None
        if len(vol) >= 21 and float(vol.iloc[-21:-1].mean()) > 0:
            vol_ratio = round(float(vol.iloc[-1]) / float(vol.iloc[-21:-1].mean()), 2)

        row = {
            **c,
            "status": "OK",
            "last_date": close.index[-1].strftime("%Y-%m-%d"),
            "last_close": last_close,
            "ret_1d": ret_1d,
            "ret_1w": ret_1w,
            "ret_1m": ret_1m,
            "ret_3m": ret_3m,
            "ret_6m": ret_6m,
            "ret_1y": ret_1y,
            "ret_ytd": ret_ytd,
            "high_52w": hi_52w,
            "low_52w": lo_52w,
            "drawdown_52w_pct": dd_52w,
            "above_50dma": is_above_50,
            "above_200dma": is_above_200,
            "vol_vs_20d": vol_ratio,
        }
        stocks_out.append(row)

        # Deterministic stock-level alerts
        if ret_1d is not None and abs(ret_1d) >= 5.0:
            direction = "surged" if ret_1d > 0 else "dropped"
            alerts.append({
                "severity": "HIGH" if abs(ret_1d) >= 8.0 else "MEDIUM",
                "type": "PRICE_MOVE",
                "entity": c["id"],
                "message": f"{c['name']} {direction} {ret_1d:+.2f}% today (close ₹{last_close}).",
            })
        if vol_ratio is not None and vol_ratio >= 2.5:
            alerts.append({
                "severity": "MEDIUM",
                "type": "VOLUME_SPIKE",
                "entity": c["id"],
                "message": f"{c['name']} traded {vol_ratio:.1f}x its 20-day average volume.",
            })

    # Build Equal-Weight Custom India Solar Index (rebased to 100 over trailing 1Y)
    bench_close = get_close(BENCHMARK_TICKER)
    index_series = []
    solar_stats = {}
    if not close_df.empty:
        daily_rets = close_df.pct_change(fill_method=None)
        ew_ret = daily_rets.mean(axis=1).fillna(0.0)
        solar_idx = (1.0 + ew_ret).cumprod()
        tail_idx = solar_idx.tail(252)
        if not tail_idx.empty:
            solar_rebased = (tail_idx / float(tail_idx.iloc[0])) * 100.0
            bench_aligned = bench_close.reindex(tail_idx.index).ffill()
            bench_rebased = (
                (bench_aligned / float(bench_aligned.dropna().iloc[0])) * 100.0
                if not bench_aligned.dropna().empty
                else pd.Series(dtype=float)
            )
            for dt, val in solar_rebased.items():
                bval = bench_rebased.get(dt)
                index_series.append({
                    "date": dt.strftime("%Y-%m-%d"),
                    "solar_ew": round(float(val), 2),
                    "nifty500": round(float(bval), 2) if pd.notna(bval) else None,
                })

        s_dd = round((float(solar_idx.iloc[-1]) / float(solar_idx.tail(252).max()) - 1.0) * 100.0, 2)
        s_1m = pct_return(solar_idx, 21)
        b_1m = pct_return(bench_close, 21) if not bench_close.empty else None
        rel_1m = round(s_1m - b_1m, 2) if (s_1m is not None and b_1m is not None) else None

        solar_stats = {
            "ret_1d": pct_return(solar_idx, 1),
            "ret_1m": s_1m,
            "ret_3m": pct_return(solar_idx, 63),
            "ret_1y": pct_return(solar_idx, 252),
            "ret_ytd": ytd_return(solar_idx),
            "drawdown_52w_pct": s_dd,
            "nifty500_ret_1m": b_1m,
            "nifty500_ret_1y": pct_return(bench_close, 252) if not bench_close.empty else None,
            "rel_vs_nifty500_1m_pct": rel_1m,
            "pct_above_50dma": round((above_50 / dma50_count) * 100.0, 1) if dma50_count else None,
            "pct_above_200dma": round((above_200 / dma200_count) * 100.0, 1) if dma200_count else None,
            "above_50dma_count": above_50,
            "dma50_total": dma50_count,
            "above_200dma_count": above_200,
            "dma200_total": dma200_count,
        }

        # Sector-level deterministic alerts
        if solar_stats["pct_above_50dma"] is not None and solar_stats["pct_above_50dma"] < 30.0:
            alerts.insert(0, {
                "severity": "HIGH",
                "type": "SECTOR_BREADTH",
                "entity": "SOLAR_INDEX",
                "message": (
                    f"Weak breadth: only {above_50}/{dma50_count} ({solar_stats['pct_above_50dma']}%) "
                    f"tracked solar stocks are above their 50-DMA."
                ),
            })
        if s_dd <= -15.0:
            alerts.insert(0, {
                "severity": "HIGH",
                "type": "SECTOR_DRAWDOWN",
                "entity": "SOLAR_INDEX",
                "message": f"Custom India Solar Index (EW) is {s_dd:.1f}% below its 52-week high.",
            })
        if rel_1m is not None and abs(rel_1m) >= 5.0:
            verb = "outperforming" if rel_1m > 0 else "underperforming"
            alerts.insert(0, {
                "severity": "MEDIUM",
                "type": "RELATIVE_STRENGTH",
                "entity": "SOLAR_INDEX",
                "message": f"Solar Index is {verb} Nifty 500 by {abs(rel_1m):.2f}% over the last 1 month.",
            })

    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    PRICES_OUT.write_text(
        json.dumps(
            {
                "updated_at_ist": now_ist,
                "benchmark": BENCHMARK_TICKER,
                "solar_index_stats": solar_stats,
                "index_series": index_series,
                "stocks": stocks_out,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    ALERTS_OUT.write_text(
        json.dumps(
            {
                "updated_at_ist": now_ist,
                "alert_count": len(alerts),
                "alerts": alerts,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Saved {len(stocks_out)} stocks & {len(alerts)} alerts at {now_ist}.")


if __name__ == "__main__":
    main()
