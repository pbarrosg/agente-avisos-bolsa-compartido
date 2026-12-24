"""Ficha detallada de uno o varios valores para valorar una alerta.

Uso: python -m agent.inspect_symbols CAT GOOGL
"""
import sys

import pandas as pd
import yaml

from . import news
from .data import fetch_history
from .indicators import rsi, sma


def ficha(sym: str, rules: list[dict], item: dict | None = None) -> str:
    df = fetch_history(sym, period="5y", require_fresh=False)  # solo informa
    c, h = df.Close, df.High
    last = c.iloc[-1]
    w = h.iloc[-252:]
    hi, hi_date = w.max(), w.idxmax()
    dd = (c / h.rolling(252, min_periods=60).max() - 1) * 100
    out = [f"===== {sym}  ({c.index[-1].date()})",
           f"Precio {last:.2f} | máx. 52 sem. {hi:.2f} el {hi_date.date()} ({(last / hi - 1) * 100:+.1f} %) | "
           f"mín. 52 sem. {c.iloc[-252:].min():.2f}"]
    rets = {k: (last / c.iloc[-n - 1] - 1) * 100 for k, n in (("1 sem", 5), ("1 mes", 21), ("3 meses", 63), ("6 meses", 126), ("1 año", 252))}
    out.append("Rentabilidad: " + " | ".join(f"{k} {v:+.1f} %" for k, v in rets.items()))
    s50, s200 = sma(c, 50).iloc[-1], sma(c, 200).iloc[-1]
    out.append(f"RSI14 {rsi(c).iloc[-1]:.0f} | SMA50 {s50:.2f} ({(last / s50 - 1) * 100:+.1f} %) | "
               f"SMA200 {s200:.2f} ({(last / s200 - 1) * 100:+.1f} %) | tendencia {'alcista' if s50 > s200 else 'BAJISTA'} (SMA50 {'>' if s50 > s200 else '<'} SMA200)")
    vol = c.pct_change().iloc[-252:].std() * (252 ** 0.5) * 100
    out.append(f"Volatilidad anual {vol:.0f} % | volumen 5 días vs media 3 meses: {df.Volume.iloc[-5:].mean() / df.Volume.iloc[-63:].mean():.1f}x")
    for r in rules:
        if r["type"] == "drop_from_high":
            below = dd <= -r["value"]
            if below.iloc[-1]:
                start = below[::-1].idxmin() if (~below).any() else below.index[0]
                first = below.loc[start:].index[1] if len(below.loc[start:]) > 1 else start
                days = len(c.loc[first:])
                out.append(f"Regla caída −{r['value']} %: activa desde {first.date()} ({days} sesiones); "
                           f"precio entonces {c.loc[first]:.2f} -> ahora {(last / c.loc[first] - 1) * 100:+.1f} % desde la señal")
    heads = news.headlines(item or {"symbol": sym}, days=14, limit=5)
    out.append("Noticias (14 días):\n" + (news.format_headlines(heads) or "   (ninguna)"))
    return "\n".join(out)


def main():
    syms = sys.argv[1:] or sys.exit(__doc__)
    cfg = yaml.safe_load(open("config.yaml"))
    items = {i["symbol"]: i for i in cfg["watchlist"]}
    for s in syms:
        try:
            item = items.get(s, {"symbol": s})
            print(ficha(s, item.get("rules", [{"type": "drop_from_high", "value": 20}]), item) + "\n")
        except Exception as e:
            print(f"===== {s}: error {e}\n")


if __name__ == "__main__":
    main()
