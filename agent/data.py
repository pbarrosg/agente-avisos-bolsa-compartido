"""Datos de mercado (Yahoo Finance vía yfinance)."""
from datetime import datetime, timedelta, timezone

import pandas as pd

MAX_STALE_DAYS = 7  # más allá no es un festivo ni un retraso de Yahoo: es un error de datos


class StaleData(Exception):
    """Falta el cierre de la última sesión: no se debe avisar ni operar con este precio."""


def check_fresh(df: pd.DataFrame, now: datetime) -> None:
    """Exige una vela del día laborable anterior o posterior, en la hora local de la bolsa.

    A primera hora Yahoo puede no traer aún el cierre de ayer. Tras un festivo tampoco lo hay:
    en ese caso solo se espera hasta que abra la bolsa y aparezca la vela de hoy.
    """
    last = df.index[-1].date()
    today = now.astimezone(df.index.tz).date()
    expected = today - timedelta(days=1)
    while expected.weekday() >= 5:
        expected -= timedelta(days=1)
    if last >= expected:
        return
    if (today - last).days > MAX_STALE_DAYS:
        raise RuntimeError(f"datos sin actualizar desde {last}")
    raise StaleData(f"último cierre {last}, falta el de {expected}")


def fetch_history(symbol: str, period: str = "2y", require_fresh: bool = True) -> pd.DataFrame:
    import yfinance as yf

    df = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=False)
    if df is not None:
        df = df.dropna(subset=["Close"])
    if df is None or df.empty:
        raise RuntimeError(f"sin datos para {symbol}")
    if require_fresh:
        check_fresh(df, datetime.now(timezone.utc))
    return df[["Open", "High", "Low", "Close", "Volume"]]
