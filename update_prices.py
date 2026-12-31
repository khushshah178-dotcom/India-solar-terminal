"""
Daily Weekday 4:25-4:30 PM IST Market & Regime Updater
India Solar Intelligence Terminal v1.1

Fetches FULL available daily history (period='max') via yfinance for all
companies in data/companies.json plus Nifty 500 (^CRSLDX), computes:
- 1D, 1W, 1M, 3M, 6M, 1Y, 3Y, 5Y, YTD absolute returns + 3Y/5Y CAGR
- 3 Equal-Weight Sub-Indices:
    * All Value Chain (all 22)
    * Pure-Play Manufacturing (10)
    * EPC + IPP (9)
- Full daily index history series for 1M / 3M / 6M / 1Y / 3Y / 5Y / MAX charts
- Deterministic threshold-based Desk Alerts written to data/desk_alerts.json
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
COMPANIES_FILE = DATA_DIR / "companies.json"
PRICES_OUT = DATA_DIR / "prices_daily.json"
ALERTS_OUT = DATA_DIR / "desk_alerts.json"

BENCHMARK_TICKER = "^CRSLDX"  # Nifty 500
IST = timezone(timedelta(hours=5, minutes=30))

MFG_LAYERS = {"Integrated Cell & Module", "Module & Ancillary"}
EPC_IPP_LAYERS = {"Solar EPC & O&M", "Renewable IPP"}


def pct_return(series: pd.Series, lookback: int) -> float | None:
    s = series.dropna()
    if len(s) <= lookback:
        return None
    prev = float(s.iloc[-(lookback + 1)])
    curr = float(s.iloc[-1])
    if prev == 0:
        return None
    return round((curr / prev - 1.0) * 100.0, 2)


def cagr_return(series: pd.Series, lookback: int, years: float) -> float | None:
    s = series.dropna()
    if len(s) <= lookback or years <= 0:
        return None
    prev = float(s.iloc[-(lookback + 1)])
    curr = float(s.iloc[-1])
    if prev <= 0 or curr <= 0:
        return None
    return round(((curr / prev) ** (1.0 / years) - 1.0) * 100.0, 2)


def ytd_return(series: pd.Series) -> float | None:
    s = series.dropna()
    if s.empty:
        return None
    curr_year = s.index[-1].year
    prev_year = s[s.index.year < curr_year]
    if prev_year.empty:
        return round((float(s.iloc[-1]) / float(s.iloc[0]) - 1.0) * 100.0, 2)
    return round((float(s.iloc[-1]) / float(prev_year.iloc[-1]) - 1.0) * 100.0, 2)


def build_ew_index(df: pd.DataFrame) -> pd.Series:
    if df.empty:
        return pd.Series(dtype=float)
    daily_rets = df.pct_change(fill_method=None)
    ew_ret = daily_rets.mean(axis=1).fillna(0.0)
    return (1.0 + ew_ret).cumprod()


def index_stats(idx: pd.Series, bench: pd.Series) -> dict:
    if idx.empty:
        return {}
    hi_52w = float(idx.tail(252).max())
    s_dd = round((float(idx.iloc[-1]) / hi_52w - 1.0) * 100.0, 2) if hi_52w else None
    s_1m = pct_return(idx, 21)
    b_1m = pct_return(bench, 21) if not bench.empty else None
    return {
        "ret_1d": pct_return(idx, 1),
        "ret_1m": s_1m,
        "ret_3m": pct_return(idx, 63),
        "ret_6m": pct_return(idx, 126),
        "ret_1y": pct_return(idx, 252),
        "ret_3y": pct_return(idx, 756),
        "ret_5y": pct_return(idx, 1260),
        "cagr_3y": cagr_return(idx, 756, 3.0),
        "cagr_5y": cagr_return(idx, 1260, 5.0),
        "ret_ytd": ytd_return(idx),
        "drawdown_52w_pct": s_dd,
        "nifty500_ret_1m": b_1m,
        "nifty500_ret_3m": pct_return(bench, 63) if not bench.empty else None,
        "nifty500_ret_6m": pct_return(bench, 126) if not bench.empty else None,
        "nifty500_ret_1y": pct_return(bench, 252) if not bench.empty else None,
        "nifty500_ret_3y": pct_return(bench, 756) if not bench.empty else None,
        "nifty500_ret_5y": pct_return(bench, 1260) if not bench.empty else None,
        "rel_vs_nifty500_1m_pct": round(s_1m - b_1m, 2) if (s_1m is not None and b_1m is not None) else None,
    }


def main() -> None:
    companies = json.loads(COMPANIES_FILE.read_text(encoding="utf-8"))
    tickers = [c["ticker_yf"] for c in companies] + [BENCHMARK_TICKER]

    print(f"Fetching FULL history (period='max') for {len(tickers)} tickers...")
    raw = yf.download(
        tickers=tickers,
        period="max",
        interval="1d",
        auto_adjust=True,
        group_by="ticker",
        progress=False,
        threads=True,
    )

    def get_col(t: str, col: str) -> pd.Series:
        try:
            if isinstance(raw.columns, pd.MultiIndex):
                if t in raw.columns.get_level_values(0):
                    return raw[t][col].dropna()
            elif col in raw.columns:
                return raw[col].dropna()
        except Exception:
            pass
        return pd.Series(dtype=float)

    stocks_out = []
    series_all: dict[str, pd.Series] = {}
    series_mfg: dict[str, pd.Series] = {}
    series_epc_ipp: dict[str, pd.Series] = {}
    above_50 = 0
    above_200 = 0
    dma50_count = 0
    dma200_count = 0
    alerts = []

    for c in companies:
        t = c["ticker_yf"]
        close = get_col(t, "Close")
        vol = get_col(t, "Volume")
        if close.empty:
            stocks_out.append({**c, "status": "NO_DATA", "history_days": 0})
            continue

        series_all[c["id"]] = close
        layer = c.get("bucket") or c.get("layer") or ""
        if layer in MFG_LAYERS:
            series_mfg[c["id"]] = close
        if layer in EPC_IPP_LAYERS:
            series_epc_ipp[c["id"]] = close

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
        vol_ratio = None
        if len(vol) >= 21 and float(vol.iloc[-21:-1].mean()) > 0:
            vol_ratio = round(float(vol.iloc[-1]) / float(vol.iloc[-21:-1].mean()), 2)

        row = {
            **c,
            "status": "OK" if len(close) >= 50 else "IPO_LT_50D",
            "history_days": int(len(close)),
            "first_date": close.index[0].strftime("%Y-%m-%d"),
            "last_date": close.index[-1].strftime("%Y-%m-%d"),
            "last_close": last_close,
            "ret_1d": ret_1d,
            "ret_1w": pct_return(close, 5),
            "ret_1m": pct_return(close, 21),
            "ret_3m": pct_return(close, 63),
            "ret_6m": pct_return(close, 126),
            "ret_1y": pct_return(close, 252),
            "ret_3y": pct_return(close, 756),
            "ret_5y": pct_return(close, 1260),
            "cagr_3y": cagr_return(close, 756, 3.0),
            "cagr_5y": cagr_return(close, 1260, 5.0),
            "ret_ytd": ytd_return(close),
            "high_52w": hi_52w,
            "low_52w": lo_52w,
            "drawdown_52w_pct": dd_52w,
            "above_50dma": is_above_50,
            "above_200dma": is_above_200,
            "vol_vs_20d": vol_ratio,
        }
        stocks_out.append(row)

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

    close_all = pd.concat(series_all, axis=1).sort_index() if series_all else pd.DataFrame()
    close_mfg = pd.concat(series_mfg, axis=1).sort_index() if series_mfg else pd.DataFrame()
    close_epc_ipp = pd.concat(series_epc_ipp, axis=1).sort_index() if series_epc_ipp else pd.DataFrame()

    bench_close = get_col(BENCHMARK_TICKER, "Close")
    idx_all = build_ew_index(close_all)
    idx_mfg = build_ew_index(close_mfg)
    idx_epc = build_ew_index(close_epc_ipp)

    # Full aligned daily series (append-friendly; cap at 10Y trading days only if huge)
    index_series = []
    if not idx_all.empty:
        # Restrict start to max 10Y (2520 trading days) for crisp JSON size while preserving 5Y+MAX
        idx_dates = idx_all.tail(2520).index
        all_a = idx_all.reindex(idx_dates).ffill()
        mfg_a = idx_mfg.reindex(idx_dates).ffill() if not idx_mfg.empty else pd.Series(dtype=float)
        epc_a = idx_epc.reindex(idx_dates).ffill() if not idx_epc.empty else pd.Series(dtype=float)
        ben_a = bench_close.reindex(idx_dates).ffill() if not bench_close.empty else pd.Series(dtype=float)

        for dt in idx_dates:
            index_series.append({
                "date": dt.strftime("%Y-%m-%d"),
                "solar_all": round(float(all_a.loc[dt]), 6) if pd.notna(all_a.get(dt)) else None,
                "solar_mfg": round(float(mfg_a.loc[dt]), 6) if (not mfg_a.empty and pd.notna(mfg_a.get(dt))) else None,
                "solar_epc_ipp": round(float(epc_a.loc[dt]), 6) if (not epc_a.empty and pd.notna(epc_a.get(dt))) else None,
                "nifty500": round(float(ben_a.loc[dt]), 2) if (not ben_a.empty and pd.notna(ben_a.get(dt))) else None,
            })

    all_stats = index_stats(idx_all, bench_close)
    all_stats.update({
        "pct_above_50dma": round((above_50 / dma50_count) * 100.0, 1) if dma50_count else None,
        "pct_above_200dma": round((above_200 / dma200_count) * 100.0, 1) if dma200_count else None,
        "above_50dma_count": above_50,
        "dma50_total": dma50_count,
        "above_200dma_count": above_200,
        "dma200_total": dma200_count,
        "universe_count": len(companies),
    })

    sub_indices = {
        "all_22": {"label": f"All Value Chain ({len(close_all.columns)})", **all_stats},
        "mfg_10": {"label": f"Pure-Play Manufacturing ({len(close_mfg.columns)})", **index_stats(idx_mfg, bench_close)},
        "epc_ipp_9": {"label": f"EPC + IPP ({len(close_epc_ipp.columns)})", **index_stats(idx_epc, bench_close)},
    }

    if all_stats.get("pct_above_50dma") is not None and all_stats["pct_above_50dma"] < 30.0:
        alerts.insert(0, {
            "severity": "HIGH",
            "type": "SECTOR_BREADTH",
            "entity": "SOLAR_INDEX",
            "message": (
                f"Weak breadth: only {above_50}/{dma50_count} ({all_stats['pct_above_50dma']}%) "
                f"stocks with ≥50 trading days are above their 50-DMA."
            ),
        })
    s_dd = all_stats.get("drawdown_52w_pct")
    if s_dd is not None and s_dd <= -15.0:
        alerts.insert(0, {
            "severity": "HIGH",
            "type": "SECTOR_DRAWDOWN",
            "entity": "SOLAR_INDEX",
            "message": f"Custom India Solar Index (EW) is {s_dd:.1f}% below its 52-week high.",
        })
    rel_1m = all_stats.get("rel_vs_nifty500_1m_pct")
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
                "schema_version": "1.1",
                "benchmark": BENCHMARK_TICKER,
                "solar_index_stats": all_stats,
                "sub_indices": sub_indices,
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
    print(f"Saved {len(stocks_out)} stocks, 3 sub-indices, {len(index_series)} history rows & {len(alerts)} alerts at {now_ist}.")


if __name__ == "__main__":
    main()
