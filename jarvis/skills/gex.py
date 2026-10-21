"""Gamma exposure (GEX) levels, computed from the public options chain.

Dealer gamma per strike is approximated the usual way: calls count positive,
puts negative, scaled to dollars per 1% move in the underlying. It is an
estimate from open interest and implied vol, not a measurement of real dealer
positioning.
"""

import math
from datetime import date, datetime

from anthropic import beta_tool

from .. import memory
from .trading import _yfinance

LEVELS_FILE = "trading/gex-levels.md"
DEFAULT_SYMBOLS = "SPY,QQQ"
CONTRACT_SIZE = 100


def _bs_gamma(spot: float, strike: float, years: float, vol: float) -> float:
    if spot <= 0 or strike <= 0 or years <= 0 or vol <= 0:
        return 0.0
    d1 = (math.log(spot / strike) + 0.5 * vol * vol * years) / (vol * math.sqrt(years))
    pdf = math.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi)
    return pdf / (spot * vol * math.sqrt(years))


def net_gex_by_strike(spot: float, options: list[tuple[str, float, float, float, float]]) -> dict[float, float]:
    """options: (kind "call"/"put", strike, years to expiry, implied vol, open interest)."""
    out: dict[float, float] = {}
    for kind, strike, years, vol, oi in options:
        gamma = _bs_gamma(spot, strike, max(years, 1 / 365 / 6.5), vol)
        exposure = gamma * oi * CONTRACT_SIZE * spot * spot * 0.01
        out[strike] = out.get(strike, 0.0) + (exposure if kind == "call" else -exposure)
    return out


def levels_from_gex(spot: float, by_strike: dict[float, float], calls: dict[float, float], puts: dict[float, float]) -> dict:
    strikes = sorted(by_strike)
    flip = None
    for lo, hi in zip(strikes, strikes[1:]):
        a, b = by_strike[lo], by_strike[hi]
        if a * b < 0:
            point = lo + (hi - lo) * (-a / (b - a))
            if flip is None or abs(point - spot) < abs(flip - spot):
                flip = point
    near = [s for s in strikes if abs(s - spot) / spot <= 0.10]
    return {
        "call_wall": max(near, key=lambda s: calls.get(s, 0.0), default=None),
        "put_wall": max(near, key=lambda s: puts.get(s, 0.0), default=None),
        "gamma_flip": flip,
        "total_net_gex": sum(by_strike.values()),
    }


def compute(symbol: str, max_days: int = 30) -> dict:
    yf = _yfinance()
    if yf is None:
        raise RuntimeError("yfinance is not installed - run: pip install yfinance")
    ticker = yf.Ticker(symbol)
    spot = float(ticker.history(period="1d")["Close"].iloc[-1])
    today = date.today()
    options, calls, puts = [], {}, {}
    for exp in ticker.options:
        days = (datetime.strptime(exp, "%Y-%m-%d").date() - today).days
        if days < 0 or days > max_days:
            continue
        chain = ticker.option_chain(exp)
        for kind, frame in (("call", chain.calls), ("put", chain.puts)):
            for row in frame.itertuples():
                oi = getattr(row, "openInterest", 0) or 0
                vol = getattr(row, "impliedVolatility", 0) or 0
                if oi != 1 and oi > 0 and vol > 0.01:
                    options.append((kind, float(row.strike), days / 365, float(vol), float(oi)))
    if not options:
        raise RuntimeError(f"no usable option data for {symbol}")
    for kind, strike, years, vol, oi in options:
        g = _bs_gamma(spot, strike, max(years, 1 / 365 / 6.5), vol) * oi * CONTRACT_SIZE * spot * spot * 0.01
        (calls if kind == "call" else puts)[strike] = (calls if kind == "call" else puts).get(strike, 0.0) + g
    by_strike = net_gex_by_strike(spot, options)
    return {"symbol": symbol.upper(), "spot": spot, **levels_from_gex(spot, by_strike, calls, puts)}


def _fmt(value) -> str:
    return "n/a" if value is None else f"{value:,.2f}"


@beta_tool
def update_gex_levels(symbols: str = DEFAULT_SYMBOLS) -> str:
    """Recompute today's gamma exposure levels (call wall, put wall, gamma flip)
    from live options chains and save them to trading/gex-levels.md.

    Args:
        symbols: Comma-separated tickers, e.g. "SPY,QQQ".
    """
    lines = [f"# GEX levels - {memory.today()}", "", "_Estimated from open interest and implied vol; not real dealer positioning._", ""]
    problems = []
    for symbol in [s.strip() for s in symbols.split(",") if s.strip()]:
        try:
            r = compute(symbol)
        except Exception as exc:
            problems.append(f"{symbol}: {exc}")
            continue
        regime = "positive gamma (dampening)" if r["spot"] > (r["gamma_flip"] or 0) else "negative gamma (amplifying)"
        lines += [
            f"## {r['symbol']} (spot {_fmt(r['spot'])})",
            f"- call wall: {_fmt(r['call_wall'])}",
            f"- put wall: {_fmt(r['put_wall'])}",
            f"- gamma flip: {_fmt(r['gamma_flip'])} - spot is in {regime}" if r["gamma_flip"] else "- gamma flip: n/a",
            f"- net GEX: ${r['total_net_gex'] / 1e9:,.2f}B per 1% move",
            "",
        ]
    if len(lines) == 4:
        return "could not update GEX levels: " + "; ".join(problems)
    memory.write(LEVELS_FILE, "\n".join(lines))
    return "\n".join(lines) + ("\nfailed: " + "; ".join(problems) if problems else "")


@beta_tool
def read_gex_levels() -> str:
    """Read the most recently saved GEX levels."""
    return memory.read(LEVELS_FILE) or "(no GEX levels saved yet - run update_gex_levels)"


TOOLS = [update_gex_levels, read_gex_levels]
