"""Backtest of the decorrelated five-system futures portfolio.

Five rule-based systems, one per market (ES, NQ, CL, NG, GC), long and short,
flat most of the time. Rules are in strategies/portafolio_descorrelacionado.md.

    python -m strategies.backtest                    # download from Yahoo, full history
    python -m strategies.backtest --start 2015-01-01
    python -m strategies.backtest --csv-dir data/    # offline: <SYMBOL>.csv with Date,Open,High,Low,Close

Execution model (deliberately conservative):
- Signals are computed on the daily close; entries fill at the NEXT day's open.
- Stops are checked against the day's high/low; a gap through the stop fills at the open.
- Exits by rule fill at the next open; time stops likewise.
- Each trade risks RISK_PER_TRADE of portfolio equity at the stop, with notional capped.
- Costs are charged per side in basis points of notional.

Known limitation: Yahoo's "=F" series are continuous front-month contracts with
unadjusted roll gaps. Roll days add noise (CL and NG most of all). For real
decisions, rerun on back-adjusted data from your broker or a data vendor.
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

RISK_PER_TRADE = 0.005  # 0.5% of equity at the stop, per system
MAX_NOTIONAL = 1.5      # cap per position, as a multiple of equity
COST_BPS = {"ES": 1.5, "NQ": 1.5, "CL": 3.0, "NG": 5.0, "GC": 2.0}
SYMBOLS = {"ES": "ES=F", "NQ": "NQ=F", "CL": "CL=F", "NG": "NG=F", "GC": "GC=F"}
BENCHMARKS = {"SPY": "SPY", "QQQ": "QQQ"}


# --------------------------------------------------------------------------- data


def load_yahoo(tickers: dict[str, str], start: str) -> dict[str, pd.DataFrame]:
    import yfinance as yf  # noqa: PLC0415

    out = {}
    for name, ticker in tickers.items():
        df = yf.Ticker(ticker).history(start=start, interval="1d", auto_adjust=False)
        if df.empty:
            raise SystemExit(f"no data for {ticker}")
        df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
        out[name] = df[["Open", "High", "Low", "Close"]].dropna()
    return out


def load_csv(directory: Path, names: list[str], start: str) -> dict[str, pd.DataFrame]:
    out = {}
    for name in names:
        df = pd.read_csv(directory / f"{name}.csv", parse_dates=["Date"], index_col="Date")
        out[name] = df.loc[start:, ["Open", "High", "Low", "Close"]].dropna()
    return out


# --------------------------------------------------------------------- indicators


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev = df["Close"].shift()
    tr = pd.concat(
        [df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()], axis=1
    ).max(axis=1)
    return tr.rolling(n).mean()


def rsi(close: pd.Series, n: int) -> pd.Series:
    delta = close.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / down.replace(0, np.nan))


# ------------------------------------------------------------------------ systems
#
# Each system returns a frame with, per day (all known at that day's close):
#   long_entry, short_entry : bool, enter at next open
#   long_exit, short_exit   : bool, exit at next open
#   stop_atr                : float, stop distance in ATRs from the entry fill
#   max_days                : int, time stop in bars


@dataclass
class System:
    name: str
    market: str
    idea: str
    stop_atr: float
    max_days: int
    signals: callable = field(repr=False)


def sys_es(df: pd.DataFrame) -> pd.DataFrame:
    """ES: short-term mean reversion, long only, in an uptrend."""
    c = df["Close"]
    r2 = rsi(c, 2)
    trend = c > c.rolling(200).mean()
    return pd.DataFrame(
        {
            "long_entry": trend & (r2 < 10),
            "short_entry": False,
            "long_exit": c > df["High"].shift(1),
            "short_exit": False,
        },
        index=df.index,
    )


def sys_nq(df: pd.DataFrame) -> pd.DataFrame:
    """NQ: mean reversion both ways, trading with the 200-day regime."""
    c = df["Close"]
    r2 = rsi(c, 2)
    sma200 = c.rolling(200).mean()
    sma5 = c.rolling(5).mean()
    return pd.DataFrame(
        {
            "long_entry": (c > sma200) & (r2 < 5),
            "short_entry": (c < sma200) & (r2 > 95),
            "long_exit": c > sma5,
            "short_exit": c < sma5,
        },
        index=df.index,
    )


def sys_cl(df: pd.DataFrame) -> pd.DataFrame:
    """CL: trend breakout, both ways, only when volatility is expanding."""
    c = df["Close"]
    a = atr(df, 14)
    expanding = a > a.rolling(50).mean()
    hi20 = df["High"].rolling(20).max().shift(1)
    lo20 = df["Low"].rolling(20).min().shift(1)
    hi10 = df["High"].rolling(10).max().shift(1)
    lo10 = df["Low"].rolling(10).min().shift(1)
    return pd.DataFrame(
        {
            "long_entry": expanding & (c > hi20),
            "short_entry": expanding & (c < lo20),
            "long_exit": c < lo10,
            "short_exit": c > hi10,
        },
        index=df.index,
    )


def sys_ng(df: pd.DataFrame) -> pd.DataFrame:
    """NG: short-biased momentum (structural contango decay), longs only in winter."""
    c = df["Close"]
    sma50 = c.rolling(50).mean()
    lo10 = df["Low"].rolling(10).min().shift(1)
    hi10 = df["High"].rolling(10).max().shift(1)
    lo5 = df["Low"].rolling(5).min().shift(1)
    hi5 = df["High"].rolling(5).max().shift(1)
    winter = pd.Series(df.index.month.isin([10, 11, 12, 1]), index=df.index)
    return pd.DataFrame(
        {
            "long_entry": winter & (c > sma50) & (c > hi10),
            "short_entry": (c < sma50) & (c < lo10),
            "long_exit": c < lo5,
            "short_exit": c > hi5,
        },
        index=df.index,
    )


def sys_gc(df: pd.DataFrame) -> pd.DataFrame:
    """GC: buy pullbacks inside an uptrend, long only."""
    c = df["Close"]
    trend = (c > c.rolling(100).mean()) & (c.rolling(100).mean() > c.rolling(100).mean().shift(20))
    lo5 = df["Low"].rolling(5).min().shift(1)
    hi5 = df["High"].rolling(5).max().shift(1)
    return pd.DataFrame(
        {
            "long_entry": trend & (c < lo5),
            "short_entry": False,
            "long_exit": c > hi5,
            "short_exit": False,
        },
        index=df.index,
    )


SYSTEMS = [
    System("ES_reversion", "ES", "reversion largo en tendencia alcista", 2.5, 5, sys_es),
    System("NQ_reversion", "NQ", "reversion largo/corto segun regimen", 2.0, 5, sys_nq),
    System("CL_breakout", "CL", "ruptura con expansion de volatilidad", 2.0, 30, sys_cl),
    System("NG_momentum", "NG", "momentum sesgo corto, largos en invierno", 2.0, 20, sys_ng),
    System("GC_pullback", "GC", "compra de retrocesos en tendencia", 2.0, 10, sys_gc),
]


# ------------------------------------------------------------------------- engine


def run_system(system: System, df: pd.DataFrame) -> tuple[pd.Series, pd.Series, list[dict]]:
    """Return daily P&L as a fraction of equity (fixed-fractional, non-compounded
    per trade), a 0/1 exposure series, and the trade list."""
    sig = system.signals(df).fillna(False)
    a = atr(df, 14)
    o, h, l, c = (df[k].to_numpy() for k in ("Open", "High", "Low", "Close"))
    idx = df.index
    n = len(df)
    pnl = np.zeros(n)
    expo = np.zeros(n)
    cost = COST_BPS[system.market] / 1e4
    trades: list[dict] = []

    pos = 0           # +1 long, -1 short
    entry = stop = size = 0.0
    entry_i = 0
    pending = 0       # signal from yesterday's close: +1/-1 enter, 2 exit

    for i in range(1, n):
        # 1) act on yesterday's close signal at today's open
        if pos and pending == 2:
            pnl[i] += size * pos * (o[i] - c[i - 1]) / c[i - 1] - size * cost
            trades[-1].update(exit_date=idx[i], exit=o[i])
            pos, pending = 0, 0
        if not pos and pending in (1, -1) and not math.isnan(a.iloc[i - 1]):
            pos = pending
            entry, entry_i = o[i], i
            dist = system.stop_atr * a.iloc[i - 1]
            stop = entry - pos * dist
            size = min(RISK_PER_TRADE / (dist / entry), MAX_NOTIONAL)  # notional / equity
            pnl[i] -= size * cost
            trades.append(dict(system=system.name, side=pos, entry_date=idx[i], entry=entry))
            ref = entry
        elif pos:
            ref = c[i - 1]
        pending = 0

        # 2) hold through today: stop check, then mark to close
        if pos:
            expo[i] = 1
            hit = (pos == 1 and l[i] <= stop) or (pos == -1 and h[i] >= stop)
            if hit:
                fill = min(o[i], stop) if pos == 1 else max(o[i], stop)
                pnl[i] += size * pos * (fill - ref) / ref - size * cost
                trades[-1].update(exit_date=idx[i], exit=fill)
                pos = 0
                continue
            pnl[i] += size * pos * (c[i] - ref) / ref

            # 3) exit signals for tomorrow's open
            row = sig.iloc[i]
            rule_exit = (pos == 1 and row["long_exit"]) or (pos == -1 and row["short_exit"])
            if rule_exit or (i - entry_i + 1) >= system.max_days:
                pending = 2
        else:
            row = sig.iloc[i]
            if row["long_entry"]:
                pending = 1
            elif row["short_entry"]:
                pending = -1

    for t in trades:
        if "exit" in t:
            t["ret_pct"] = (t["exit"] / t["entry"] - 1) * 100 * t["side"]
    return pd.Series(pnl, index=idx), pd.Series(expo, index=idx), trades


# ------------------------------------------------------------------------ metrics


def stats(daily: pd.Series, exposure: pd.Series | None = None) -> dict:
    eq = (1 + daily).cumprod()
    years = max(len(daily) / 252, 1e-9)
    dd = eq / eq.cummax() - 1
    vol = daily.std() * math.sqrt(252)
    out = {
        "CAGR %": (eq.iloc[-1] ** (1 / years) - 1) * 100,
        "Vol %": vol * 100,
        "Sharpe": daily.mean() * 252 / vol if vol else float("nan"),
        "MaxDD %": dd.min() * 100,
    }
    if exposure is not None:
        out["Exposicion %"] = exposure.mean() * 100
    return out


def stress_windows(bench: pd.Series, threshold: float = -0.10) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Peak-to-trough windows where the benchmark fell more than `threshold`."""
    eq = bench / bench.iloc[0]
    peak_val, peak_day = eq.iloc[0], eq.index[0]
    trough_val, trough_day = peak_val, peak_day
    windows = []
    for day, v in eq.items():
        if v > peak_val:
            if trough_val / peak_val - 1 <= threshold:
                windows.append((peak_day, trough_day))
            peak_val, peak_day = v, day
            trough_val, trough_day = v, day
        elif v < trough_val:
            trough_val, trough_day = v, day
    if trough_val / peak_val - 1 <= threshold:
        windows.append((peak_day, trough_day))
    return windows


def fmt(d: dict) -> str:
    return "  ".join(f"{k} {v:7.2f}" for k, v in d.items())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--split", default="2018-01-01", help="in-sample / out-of-sample boundary")
    ap.add_argument("--csv-dir", type=Path, help="offline data: <NAME>.csv per market and SPY/QQQ")
    ap.add_argument("--trades", type=Path, help="write the trade list to this CSV")
    args = ap.parse_args()

    names = list(SYMBOLS) + list(BENCHMARKS)
    data = (
        load_csv(args.csv_dir, names, args.start)
        if args.csv_dir
        else load_yahoo({**SYMBOLS, **BENCHMARKS}, args.start)
    )

    pnls, expos, all_trades = {}, {}, []
    for s in SYSTEMS:
        p, e, t = run_system(s, data[s.market])
        pnls[s.name], expos[s.name] = p, e
        all_trades += t

    pnl = pd.DataFrame(pnls).fillna(0.0)
    expo = pd.DataFrame(expos).fillna(0.0)
    port = pnl.sum(axis=1)
    any_open = (expo.sum(axis=1) > 0).astype(float)
    spy = data["SPY"]["Close"].reindex(port.index).ffill()
    qqq = data["QQQ"]["Close"].reindex(port.index).ffill()
    spy_ret, qqq_ret = spy.pct_change().fillna(0), qqq.pct_change().fillna(0)

    print(f"\nPeriodo {port.index[0].date()} -> {port.index[-1].date()}\n")
    print("== Por sistema ==")
    for s in SYSTEMS:
        tr = [t for t in all_trades if t["system"] == s.name and "ret_pct" in t]
        wins = sum(t["ret_pct"] > 0 for t in tr)
        print(f"{s.name:14s} {fmt(stats(pnl[s.name], expo[s.name]))}  trades {len(tr):4d}"
              f"  acierto {100 * wins / max(len(tr), 1):5.1f}%")
    print("\n== Portafolio vs indices ==")
    print(f"{'Portafolio':14s} {fmt(stats(port, any_open))}")
    print(f"{'SPY':14s} {fmt(stats(spy_ret))}")
    print(f"{'QQQ':14s} {fmt(stats(qqq_ret))}")

    print("\n== In-sample vs out-of-sample (reglas fijas, sin reoptimizar) ==")
    for label, part in (("antes de " + args.split, port[: args.split]), ("desde " + args.split, port[args.split:])):
        if len(part) > 20:
            print(f"{label:22s} {fmt(stats(part))}")

    print("\n== Correlacion diaria ==")
    corr = pnl.assign(Portafolio=port, SPY=spy_ret).corr().round(2)
    print(corr.to_string())

    print("\n== Caidas del SPY > 10% (pico a valle) ==")
    for a, b in stress_windows(spy):
        w = port[a:b]
        print(f"{a.date()} -> {b.date()}  SPY {100 * (spy[b] / spy[a] - 1):6.1f}%"
              f"  Portafolio {100 * ((1 + w).prod() - 1):6.1f}%"
              f"  en liquidez {100 * (1 - any_open[a:b].mean()):5.1f}% de los dias")

    if args.trades:
        pd.DataFrame(all_trades).to_csv(args.trades, index=False)
        print(f"\ntrades -> {args.trades}")


if __name__ == "__main__":
    main()
