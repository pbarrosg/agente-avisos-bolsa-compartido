"""Reglas de compra/venta. Cada regla devuelve si se cumple ahora y por qué."""
from dataclasses import dataclass, field

import pandas as pd

from .indicators import rsi, sma

BUY, SELL = "COMPRA", "VENTA"


@dataclass
class Signal:
    symbol: str
    rule_id: str
    side: str
    reason: str
    price: float
    rule: dict = field(default_factory=dict)
    t212: str | None = None
    currency: str | None = None
    reminder: bool = False  # aviso repetido de una regla que ya estaba activa (no se ejecuta)
    red_flags: list = field(default_factory=list)  # titulares preocupantes sobre la empresa


def _crossed(fast: pd.Series, slow: pd.Series, up: bool) -> bool:
    if len(fast) < 2 or pd.isna(fast.iloc[-2]) or pd.isna(slow.iloc[-2]) or pd.isna(fast.iloc[-1]) or pd.isna(slow.iloc[-1]):
        return False
    if up:
        return fast.iloc[-2] <= slow.iloc[-2] and fast.iloc[-1] > slow.iloc[-1]
    return fast.iloc[-2] >= slow.iloc[-2] and fast.iloc[-1] < slow.iloc[-1]


def _price_below(df, r, pos):
    p = df.Close.iloc[-1]
    return p <= r["value"], f"precio {p:.2f} <= {r['value']}"


def _price_above(df, r, pos):
    p = df.Close.iloc[-1]
    return p >= r["value"], f"precio {p:.2f} >= {r['value']}"


def _rsi_below(df, r, pos):
    v = rsi(df.Close, r.get("period", 14)).iloc[-1]
    return bool(v <= r["value"]), f"RSI{r.get('period', 14)} = {v:.1f} <= {r['value']}"


def _rsi_above(df, r, pos):
    v = rsi(df.Close, r.get("period", 14)).iloc[-1]
    return bool(v >= r["value"]), f"RSI{r.get('period', 14)} = {v:.1f} >= {r['value']}"


def _day_drop(df, r, pos):
    chg = (df.Close.iloc[-1] / df.Close.iloc[-2] - 1) * 100
    return chg <= -r["value"], f"variación diaria {chg:+.2f} % (umbral -{r['value']} %)"


def _day_jump(df, r, pos):
    chg = (df.Close.iloc[-1] / df.Close.iloc[-2] - 1) * 100
    return chg >= r["value"], f"variación diaria {chg:+.2f} % (umbral +{r['value']} %)"


def _drop_from_high(df, r, pos):
    window = r.get("window", 252)
    high = df.High.iloc[-window:].max()
    dd = (df.Close.iloc[-1] / high - 1) * 100
    return dd <= -r["value"], f"{dd:.1f} % desde máximo de {window} sesiones ({high:.2f})"


def _golden_cross(df, r, pos):
    f, s = r.get("fast", 50), r.get("slow", 200)
    return _crossed(sma(df.Close, f), sma(df.Close, s), True), f"SMA{f} cruza por encima de SMA{s}"


def _death_cross(df, r, pos):
    f, s = r.get("fast", 50), r.get("slow", 200)
    return _crossed(sma(df.Close, f), sma(df.Close, s), False), f"SMA{f} cruza por debajo de SMA{s}"


def _cross_above_sma(df, r, pos):
    n = r.get("period", 50)
    return _crossed(df.Close, sma(df.Close, n), True), f"precio cruza por encima de SMA{n}"


def _cross_below_sma(df, r, pos):
    n = r.get("period", 50)
    return _crossed(df.Close, sma(df.Close, n), False), f"precio cruza por debajo de SMA{n}"


def _pnl(df, pos):
    if not pos or not pos.get("averagePrice"):
        return None
    # Precio actual de Trading 212 (misma divisa que el precio medio); si falta, el de Yahoo.
    price = pos.get("currentPrice") or df.Close.iloc[-1]
    return (price / pos["averagePrice"] - 1) * 100


def _stop_loss(df, r, pos):
    pnl = _pnl(df, pos)
    if pnl is None:
        return False, "sin posición"
    return pnl <= -r["value"], f"posición {pnl:+.1f} % vs precio medio {pos['averagePrice']:.2f} (stop -{r['value']} %)"


def _take_profit(df, r, pos):
    pnl = _pnl(df, pos)
    if pnl is None:
        return False, "sin posición"
    return pnl >= r["value"], f"posición {pnl:+.1f} % vs precio medio {pos['averagePrice']:.2f} (objetivo +{r['value']} %)"


RULES = {
    "price_below": (_price_below, BUY),
    "price_above": (_price_above, SELL),
    "rsi_below": (_rsi_below, BUY),
    "rsi_above": (_rsi_above, SELL),
    "day_drop": (_day_drop, BUY),
    "day_jump": (_day_jump, SELL),
    "drop_from_high": (_drop_from_high, BUY),
    "golden_cross": (_golden_cross, BUY),
    "death_cross": (_death_cross, SELL),
    "cross_above_sma": (_cross_above_sma, BUY),
    "cross_below_sma": (_cross_below_sma, SELL),
    "stop_loss": (_stop_loss, SELL),
    "take_profit": (_take_profit, SELL),
}

# Reglas de VENTA que solo tienen sentido si tienes el valor en cartera.
POSITION_ONLY = {"stop_loss", "take_profit"}


def rule_id(r: dict) -> str:
    """Identificador estable de una regla por símbolo. No incluye el umbral: cambiar un valor
    en config.yaml no debe contar como una regla nueva (eso disparaba avisos falsos)."""
    return r["type"]


def evaluate(symbol: str, df: pd.DataFrame, rules: list[dict], position: dict | None = None,
             t212: str | None = None) -> dict[str, tuple[bool, Signal]]:
    """Devuelve {rule_id: (activa, Signal)} para todas las reglas."""
    out = {}
    price = float(df.Close.iloc[-1])
    for r in rules:
        if r["type"] not in RULES:
            raise ValueError(f"regla desconocida: {r['type']} (válidas: {', '.join(RULES)})")
        fn, default_side = RULES[r["type"]]
        active, reason = fn(df, r, position)
        side = {"buy": BUY, "sell": SELL}.get(str(r.get("side", "")).lower(), default_side)
        rid = rule_id(r)
        out[rid] = (bool(active), Signal(symbol, rid, side, reason, price, r, t212))
    return out
