"""Arranque de la cuenta de PRÁCTICA: compra una sola vez los valores que ya están en zona de
compra (regla drop_from_high activa) y cruzaron su umbral hace pocas sesiones.

Uso: python -m agent.bootstrap_demo [--max-sessions 20] [--max-orders 8] [--dry-run]
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import notify
from .broker import Trading212
from .data import fetch_history
from .main import append_log, execute, label
from .rules import BUY, Signal


def sessions_below(df, value: float, window: int = 252) -> int | None:
    """Sesiones seguidas (hasta hoy) por debajo del umbral; None si hoy no lo está."""
    dd = df.Close / df.High.rolling(window, min_periods=60).max() - 1
    n = 0
    for below in (dd <= -value / 100)[::-1]:
        if not below:
            break
        n += 1
    return n or None


def main(argv=None, fetch=fetch_history, broker=None, send=notify.send):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--max-sessions", type=int, default=20)
    ap.add_argument("--max-orders", type=int, default=8)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    cfg = yaml.safe_load(Path(a.config).read_text())
    exe = dict(cfg.get("execution") or {}, max_orders_per_day=a.max_orders)
    broker = broker or Trading212.from_env("demo", "T212_DEMO")
    if not broker:
        raise SystemExit("Falta el secreto T212_DEMO_API_KEY")
    held = broker.positions()

    cands = []
    for item in cfg["watchlist"]:
        rule = next((r for r in item.get("rules", []) if r["type"] == "drop_from_high" and r.get("execute")), None)
        if not rule or not item.get("t212") or item["t212"] in held:
            continue
        try:
            df = fetch(item["symbol"])
        except Exception as e:
            print(f"[error] {item['symbol']}: {e}")
            continue
        n = sessions_below(df, rule["value"], rule.get("window", 252))
        print(f"{item['symbol']:10} sesiones bajo el umbral: {n}")
        if n and n <= a.max_sessions:
            price = float(df.Close.iloc[-1])
            sig = Signal(item["symbol"], "bootstrap", BUY, f"bajo el umbral −{rule['value']} % desde hace {n} sesiones",
                         price, rule, item["t212"], item.get("currency"))
            cands.append((n, item, sig))

    cands.sort(key=lambda c: c[0])
    chosen = cands[: a.max_orders]
    now = datetime.now(timezone.utc)
    lines = execute([c[2] for c in chosen], broker, held, exe, {"orders": {}}, now, a.dry_run)
    for line in lines:
        append_log(Path("state/orders.jsonl"), {"ts": now.isoformat(), "mode": "demo-arranque", "dry_run": a.dry_run, "result": line})
    body = "\n".join(f"{label(c[1])}: {c[2].reason}" for c in chosen) or "Ningún valor cumple el criterio."
    body += "\n\nÓrdenes:\n" + ("\n".join(lines) or "(ninguna)")
    title = f"{'🧪' if a.dry_run else '🚀'} Arranque cuenta práctica: {len(chosen)} valor(es){' (simulación)' if a.dry_run else ''}"
    print(title + "\n" + body)
    send(title, body, urgent=False)


if __name__ == "__main__":
    main()
