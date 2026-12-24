"""Cartera simulada (dinero ficticio) y posiciones anotadas a mano, para brókers sin cuenta demo ni API.

Todo se lleva en euros. Uso:  python -m agent.paper   (envía el resumen de la cartera simulada)
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import notify
from .data import fetch_history


def fetch_raw(symbol: str):
    return fetch_history(symbol, require_fresh=False)


class Fx:
    """Cambio a euros de la divisa en la que cotiza un valor (GBX = peniques de libra)."""

    def __init__(self, fetch=fetch_raw):
        self.fetch, self.rates = fetch, {"EUR": 1.0}

    def __call__(self, currency: str | None) -> float:
        cur = currency or "EUR"
        if cur not in self.rates:
            code, unit = ("GBP", 100) if cur == "GBX" else (cur, 1)
            self.rates[cur] = float(self.fetch(f"{code}EUR=X").Close.iloc[-1]) / unit
        return self.rates[cur]


class ManualBroker:
    """Compras reales que el usuario apunta en `mis_posiciones` (solo lectura)."""
    env = "manual"

    def __init__(self, rows: list[dict]):
        self._pos = {}
        for r in rows:
            q, p = float(r["cantidad"]), float(r["precio_medio_eur"])
            if q <= 0 or p <= 0:
                raise ValueError(f"mis_posiciones: {r['symbol']} necesita cantidad y precio mayores que cero")
            old = self._pos.get(r["symbol"])
            if old:  # varias compras del mismo valor: precio medio ponderado
                total = old["quantity"] + q
                p, q = (old["averagePrice"] * old["quantity"] + p * q) / total, total
            self._pos[r["symbol"]] = {"quantity": q, "averagePrice": p}

    def positions(self) -> dict:
        return {k: dict(v) for k, v in self._pos.items()}


class PaperBroker:
    """Ejecuta compras y ventas ficticias al último precio conocido y las guarda en un archivo."""
    env = "simulada"

    def __init__(self, path: Path, cfg: dict, items: dict):
        self.path, self.items = path, items
        self.fees = cfg.get("comisiones") or {}
        self.prices = {}  # último precio en euros; lo rellena el ciclo del agente
        start = float(cfg.get("capital_simulado", 10000))
        self.acc = json.loads(path.read_text()) if path.exists() else {
            "inicio": start, "efectivo": start, "realizado": 0.0, "comisiones": 0.0, "posiciones": {}}

    def positions(self) -> dict:
        return {k: {"quantity": p["cantidad"], "averagePrice": p["precio_medio"]} for k, p in self.acc["posiciones"].items()}

    def _fee(self, symbol: str, value: float) -> float:
        """Coste de una compra o una venta, en euros: fijo + % + % por cambiar de divisa."""
        item = self.items.get(symbol, {})
        f = self.fees.get(item.get("market", "bolsa")) or {}
        pct = float(f.get("porcentaje", 0))
        if item.get("currency", "EUR") != "EUR":
            pct += float(f.get("cambio_divisa", 0))
        return float(f.get("fija", 0)) + value * pct / 100

    def market_order(self, symbol: str, qty: float) -> dict:
        price, a = self.prices[symbol], self.acc
        value = abs(qty) * price
        fee = self._fee(symbol, value)
        pos = a["posiciones"].get(symbol)
        if qty > 0:
            if value + fee > a["efectivo"]:
                raise ValueError(f"no queda dinero ficticio suficiente ({a['efectivo']:.2f} €)")
            total = qty + (pos["cantidad"] if pos else 0)
            cost = value + (pos["cantidad"] * pos["precio_medio"] if pos else 0)
            a["posiciones"][symbol] = {"cantidad": round(total, 8), "precio_medio": cost / total}
            a["efectivo"] -= value + fee
            text = f"{qty:g} por {value:.2f} €"
        else:
            if not pos or -qty > pos["cantidad"] + 1e-9:
                raise ValueError("no hay posición suficiente")
            gain = -qty * (price - pos["precio_medio"])
            a["efectivo"] += value - fee
            a["realizado"] += gain
            pos["cantidad"] = round(pos["cantidad"] + qty, 8)
            if pos["cantidad"] <= 1e-6:
                del a["posiciones"][symbol]
            text = f"{-qty:g} por {value:.2f} € ({'ganancia' if gain >= 0 else 'pérdida'} {gain:+.2f} €)"
        a["comisiones"] += fee
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(a, indent=1, ensure_ascii=False))
        return {"text": f"{text}, comisión {fee:.2f} €"}


def summary(broker: PaperBroker, names: dict) -> tuple[str, str]:
    a, value, lines = broker.acc, 0.0, []
    for sym, p in sorted(a["posiciones"].items()):
        price = broker.prices.get(sym)
        now = p["cantidad"] * (price if price else p["precio_medio"])
        value += now
        pct = f"{(price / p['precio_medio'] - 1) * 100:+.1f} %" if price else "sin precio"
        lines.append(f"{names.get(sym, sym)}: {now:.2f} € ({pct})")
    total = a["efectivo"] + value
    diff = total - a["inicio"]
    body = [f"Empezaste con {a['inicio']:.2f} € ficticios. Ahora: {total:.2f} € ({diff:+.2f} €, {diff / a['inicio'] * 100:+.2f} %).",
            f"Invertido {value:.2f} € · sin invertir {a['efectivo']:.2f} €",
            f"Ventas cerradas {a['realizado']:+.2f} € · comisiones pagadas {a['comisiones']:.2f} €", ""]
    return "🧪 Resumen de tu cartera simulada", "\n".join(body + (lines or ["Todavía no hay compras simuladas."]))


def main(config="config.yaml", state="state/state.json", fetch=fetch_raw, send=notify.send):
    cfg = yaml.safe_load(Path(config).read_text())
    items = {i["symbol"]: i for i in cfg["watchlist"]}
    broker = PaperBroker(Path(state).parent / "cartera_simulada.json", cfg.get("execution") or {}, items)
    fx = Fx(fetch)
    for sym in broker.acc["posiciones"]:
        try:
            broker.prices[sym] = float(fetch(sym).Close.iloc[-1]) * fx(items.get(sym, {}).get("currency"))
        except Exception as e:
            print(f"[error] {sym}: {e}")
    title, body = summary(broker, {s: i.get("name", s) for s, i in items.items()})
    body += f"\n\n{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
    print(title + "\n" + body)
    send(title, body)


if __name__ == "__main__":
    main()
