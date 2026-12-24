"""Ciclo del agente: datos -> reglas -> alertas -> (órdenes) -> estado.

Uso:  python -m agent.main [--config config.yaml] [--state state/state.json] [--dry-run]
"""
import argparse
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import news, notify
from .broker import Trading212
from .data import StaleData, fetch_history
from .indicators import rsi
from .paper import Fx, ManualBroker, PaperBroker, fetch_raw
from .rules import BUY, POSITION_ONLY, Signal, evaluate

UTC = timezone.utc

# Señal "muy clara" (sin esperar a la calibración): caída fuerte desde el máximo de 52 semanas
# y RSI sobrevendido a la vez, sin alerta roja en las noticias. Solo informa; no compra.
CLEAR_DROP = 0.20
CLEAR_RSI = 30

# Histéresis de caída: si una regla de caída ya está activa, sigue activa mientras la caída
# no se reduzca más de estos puntos. Evita avisos repetidos cuando el precio oscila en el umbral.
HYSTERESIS_PTS = 2


HYSTERESIS_RSI = 2  # puntos de RSI: una señal de RSI activa sigue activa hasta RSI > umbral + 2


def hysteresis_rules(rules: list, state: dict, sym: str) -> list:
    """Reglas de mercado con histéresis: si ya estaban activas, la caída se relaja 2 puntos
    y el RSI se relaja 2 puntos, para no repetir avisos cuando el precio oscila en el umbral."""
    out = []
    for r in rules:
        if r["type"] == "drop_from_high" and f"{sym}|drop_from_high" in state["rules"]:
            r = {**r, "value": r["value"] - HYSTERESIS_PTS}
        elif r["type"] == "rsi_below" and f"{sym}|rsi_below" in state["rules"]:
            r = {**r, "value": r["value"] + HYSTERESIS_RSI}
        out.append(r)
    return out


def clear_limits(item: dict) -> tuple[float, float, int]:
    """(caída, RSI, sesiones) de la señal muy clara. Las criptos las cambian: para ellas un -20 % es corriente."""
    return float(item.get("clear_drop", CLEAR_DROP * 100)) / 100, float(item.get("clear_rsi", CLEAR_RSI)), int(item.get("clear_window", 252))


def clear_signal(close, high, sig: Signal, red_flags: list, item: dict | None = None) -> bool:
    """¿Es una compra con caída y RSI sobrevendido a la vez, y sin alertas rojas?"""
    min_drop, max_rsi, window = clear_limits(item or {})
    if sig.side != BUY or red_flags or len(close) < 20:
        return False
    drop = float(close.iloc[-1]) / float(high.iloc[-window:].max()) - 1
    return drop <= -min_drop and float(rsi(close).iloc[-1]) <= max_rsi


def clear_sell(close, sig: Signal, red_flags: list) -> str | None:
    """Venta muy clara: dos motivos a la vez. Devuelve la explicación, o None. (Opción `clear_sell` del config.)"""
    if sig.rule_id == "stop_loss" and red_flags:
        return "has llegado a tu límite de pérdidas y además hay una noticia preocupante"
    if sig.rule_id == "take_profit" and len(close) >= 20 and float(rsi(close).iloc[-1]) >= 70:
        return "has llegado a tu objetivo de ganancias y además se ha comprado con mucha intensidad (RSI ≥ 70)"
    return None


# ----------------------------------------------------------------- estado
def load_state(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text())
    return {"rules": {}, "orders": {}}


def save_state(path: Path, state: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1, sort_keys=True, ensure_ascii=False))


def append_log(path: Path, record: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def should_alert(state: dict, key: str, active: bool, now: datetime, remind_hours: float) -> str | None:
    """'new' al activarse una regla, 'reminder' si sigue activa cada remind_hours, None si no toca avisar."""
    entry = state["rules"].get(key)
    if not active:
        if entry:
            state["rules"].pop(key)
        return None
    if entry is None:
        state["rules"][key] = {"since": now.isoformat(), "last_alert": now.isoformat()}
        return "new"
    last = datetime.fromisoformat(entry["last_alert"])
    if remind_hours and now - last >= timedelta(hours=remind_hours):
        entry["last_alert"] = now.isoformat()
        return "reminder"
    return None


# ------------------------------------------------------------- ejecución
def execute(signals: list[Signal], broker, positions: dict, cfg: dict, state: dict,
            now: datetime, dry_run: bool) -> list[str]:
    """Ejecuta las señales con execute: true respetando los límites. Devuelve líneas de informe."""
    lines = []
    today = now.date().isoformat()
    done_today = state["orders"].get(today, 0)
    state["orders"] = {today: done_today}  # olvida días anteriores
    state["bought"] = {today: state.get("bought", {}).get(today, [])}
    decimals = int(cfg.get("quantity_decimals", 2))
    step = 10 ** -decimals

    for s in signals:
        r = s.rule
        if not r.get("execute") or s.reminder:
            continue
        tag = f"{s.side} {s.symbol}"
        if s.side == BUY and s.red_flags:
            lines.append(f"⛔ {tag}: compra bloqueada por noticia (alerta roja)")
            continue
        if not s.t212:
            lines.append(f"⛔ {tag}: falta 't212' en el watchlist, no se ejecuta")
            continue
        if done_today >= cfg.get("max_orders_per_day", 3):
            lines.append(f"⛔ {tag}: alcanzado max_orders_per_day")
            continue
        bought = state.setdefault("bought", {}).setdefault(today, [])
        if s.side == BUY and s.t212 in bought:
            lines.append(f"⛔ {tag}: ya se compró hoy (una compra por valor y día)")
            continue

        # Importes en la divisa del valor; las acciones de Londres cotizan en peniques (GBX).
        unit = 100 if s.currency == "GBX" else 1
        max_value = float(cfg.get("max_order_value", 0)) * unit
        if s.side == BUY:
            amount = min(float(r.get("amount", cfg.get("default_amount", 0))) * unit, max_value)
            qty = math.floor(amount / s.price / step) * step
            if qty <= 0:
                lines.append(f"⛔ {tag}: importe {amount} insuficiente para 1 unidad mínima")
                continue
        else:
            held = float((positions.get(s.t212) or {}).get("quantity", 0))
            qty = math.floor(held * float(r.get("sell_fraction", 1.0)) / step) * step
            if qty <= 0:
                lines.append(f"⛔ {tag}: no hay posición que vender")
                continue
            if qty * s.price > max_value and not r.get("ignore_max_value"):
                lines.append(f"⛔ {tag}: venta ~{qty * s.price:.2f} supera max_order_value "
                             "(añade ignore_max_value: true a la regla si es un stop-loss)")
                continue
            qty = -qty

        qty = round(qty, decimals)
        if dry_run or not broker:
            lines.append(f"🧪 {tag}: simulada orden a mercado de {qty} ({s.t212})")
            continue
        try:
            res = broker.market_order(s.t212, qty)
            done_today += 1
            state["orders"][today] = done_today
            if s.side == BUY:
                bought.append(s.t212)
            if broker.env == "simulada":
                lines.append(f"🧪 {tag} con dinero ficticio: {res['text']}")
                continue
            lines.append(f"✅ {tag}: orden enviada a {broker.env.upper()} — {qty} {s.t212} (id {res.get('id')}, {res.get('status')})")
        except Exception as e:
            lines.append(f"❌ {tag}: error al enviar la orden: {e}")
    return lines


def label(item: dict) -> str:
    """'Alphabet (Class A) [GOOGL · USD]' — nombre tal como aparece en Trading 212."""
    if not item.get("name"):
        return item["symbol"]
    cur = f" · {item['currency']}" if item.get("currency") else ""
    if item.get("isin"):  # sirve para buscarlo en cualquier bróker
        cur += f" · ISIN {item['isin']}"
    return f"{item['name']} [{item.get('search', item['symbol'])}{cur}]"


# ------------------------------------------------------------------ ciclo
def run(config_path: Path, state_path: Path, dry_run: bool = False, fetch=fetch_history, broker=None, exec_broker=None,
        now: datetime | None = None, send=notify.send, get_news=news.headlines,
        fetch_fx=fetch_raw) -> int:
    cfg = yaml.safe_load(config_path.read_text())
    now = now or datetime.now(UTC)
    state = load_state(state_path)
    exe = cfg.get("execution") or {}
    mode = exe.get("mode", "off")
    mode = "off" if mode is False or mode is None else str(mode).lower()  # YAML lee `off` sin comillas como False
    if mode == "live" and not exe.get("confirm_real_money"):
        print("[exec] mode=live sin confirm_real_money: true -> se ejecuta como 'off'")
        mode = "off"

    # Lectura (posiciones para stop-loss/take-profit): cuenta T212_ENV (por defecto la real), clave T212_API_KEY.
    # Ejecución: en demo, la cuenta de práctica con T212_DEMO_API_KEY; en live, la real.
    errors = []
    manual = bool(cfg.get("mis_posiciones"))
    if manual:  # compras reales apuntadas a mano: sustituyen a la lectura de Trading 212
        broker = ManualBroker(cfg["mis_posiciones"])
        for sym in set(broker.positions()) - {i["symbol"] for i in cfg["watchlist"]}:
            errors.append(f"mis_posiciones: {sym} no está en la lista de valores (watchlist) y no se vigila")
    elif broker is None:
        broker = Trading212.from_env(os.getenv("T212_ENV") or "live")
    if exec_broker is None:
        if mode == "demo":
            exec_broker = Trading212.from_env("demo", "T212_DEMO")
            if not exec_broker:
                errors.append("modo demo sin secreto T212_DEMO_API_KEY: órdenes solo simuladas")
        elif mode == "live":
            exec_broker = broker
        elif mode == "paper":
            exec_broker = PaperBroker(state_path.parent / "cartera_simulada.json", exe, {i["symbol"]: i for i in cfg["watchlist"]})
    def read_positions(b):
        try:
            return b.positions()
        except Exception as e:
            errors.append(f"Trading 212 ({b.env}): {e}")
            return {}

    positions = read_positions(broker) if broker else {}
    exec_positions = positions if exec_broker is broker else (read_positions(exec_broker) if exec_broker else {})

    # Las reglas de posición (stop-loss/take-profit) se evalúan sobre cada cuenta por separado:
    # la real solo avisa; si se ejecuta en otra cuenta (práctica), allí avisan y operan.
    separate_exec = exec_broker is not None and exec_broker is not broker
    paper = getattr(exec_broker, "env", "") == "simulada"
    accounts = [(" [tu posición]" if manual else "", positions, not separate_exec and not manual, manual)]
    if separate_exec:
        accounts.append((" [cartera simulada]" if paper else " [cuenta práctica]", exec_positions, True, paper))
    fx = Fx(fetch_fx)

    fired, ok, seen, frames, stale = [], 0, set(), {}, {}
    watched = {item["symbol"] for item in cfg["watchlist"]}
    labels = {i["symbol"]: label(i) for i in cfg["watchlist"]}
    for item in cfg["watchlist"]:
        sym, t212 = item["symbol"], item.get("t212")
        order_key = sym if paper else t212
        if now.weekday() >= 5 and (manual or paper) and item.get("market") != "cripto":
            stale[sym] = "bolsa cerrada (fin de semana)"
            continue
        rules = list(cfg.get("default_rules") or []) + list(item.get("rules") or [])
        market = [r for r in rules if r["type"] not in POSITION_ONLY]
        on_pos = [r for r in rules if r["type"] in POSITION_ONLY]
        try:
            df = fetch(sym)
            frames[sym] = df
            results = [(sym, evaluate(sym, df, hysteresis_rules(market, state, sym), None, order_key))]
            if paper:
                exec_broker.prices[sym] = float(df.Close.iloc[-1]) * fx(item.get("currency"))
            for i, (tag, pos_map, can_execute, in_eur) in enumerate(accounts):
                pos = pos_map.get(sym if in_eur else t212)
                if not pos or not on_pos:
                    continue
                if in_eur:
                    pos = {**pos, "currentPrice": float(df.Close.iloc[-1]) * fx(item.get("currency"))}
                rules_acc = on_pos if can_execute else [{**r, "execute": False} for r in on_pos]
                res = evaluate(sym, df, rules_acc, pos, order_key)
                for _, sig in res.values():
                    sig.reason += tag
                results.append((sym + ("|demo" if i else ""), res))
            ok += 1
        except StaleData as e:  # sin el último cierre no se avisa ni se opera; se reintenta en el próximo ciclo
            stale[sym] = str(e)
            continue
        except Exception as e:
            errors.append(f"{sym}: {e}")
            continue
        for key_prefix, res in results:
            for rid, (active, sig) in res.items():
                key = f"{key_prefix}|{rid}"
                seen.add(key)
                kind = should_alert(state, key, active, now, float(sig.rule.get("remind_hours", cfg.get("remind_hours", 24))))
                if kind:
                    sig.reminder, sig.currency = kind == "reminder", item.get("currency")
                    if sig.reminder:
                        sig.reason += " (recordatorio)"
                    fired.append(sig)

    # Olvida reglas o valores que ya no están en config.yaml (los que fallaron hoy se conservan).
    failed = {e.split(":")[0] for e in errors} | set(stale)
    for key in list(state["rules"]):
        sym = key.split("|")[0]
        if sym not in watched or (sym not in failed and key not in seen):  # incluye posiciones ya cerradas
            state["rules"].pop(key)

    # Noticias antes de ejecutar: una alerta roja sobre la empresa bloquea la compra automática.
    ncfg = cfg.get("news") or {}
    items = {i["symbol"]: i for i in cfg["watchlist"]}
    fresh = [s for s in fired if not s.reminder]
    # Los recordatorios no llevan noticias, salvo que cumplan caída y RSI: podrían ser señal muy clara.
    clear = {s.symbol for s in fired if s.symbol in frames
             and clear_signal(frames[s.symbol].Close, frames[s.symbol].High, s, [], items[s.symbol])}
    if cfg.get("clear_sell"):  # las ventas de posiciones también necesitan noticias
        clear |= {s.symbol for s in fresh if s.rule["type"] in POSITION_ONLY}
    news_for = []
    if ncfg.get("enabled", True):  # siempre los que pueden ejecutarse o ser señal muy clara; el resto hasta max_symbols
        to_exec = list(dict.fromkeys([s.symbol for s in fresh if s.rule.get("execute")] + sorted(clear)))
        others = [sym for sym in dict.fromkeys(s.symbol for s in fresh) if sym not in to_exec]
        news_for = to_exec + others[: max(0, int(ncfg.get("max_symbols", 8)) - len(to_exec))]
    heads = {sym: get_news(items[sym], int(ncfg.get("days", 7)), 10) for sym in news_for}
    for s in fired:
        s.red_flags = news.red_flags(items[s.symbol], heads.get(s.symbol, []))

    exec_lines = []
    if fired and mode in ("demo", "live", "paper"):
        exec_lines = execute(fired, exec_broker, exec_positions, exe, state, now, dry_run)

    for s in fired:
        append_log(state_path.parent / "alerts.jsonl", {"ts": now.isoformat(), "symbol": s.symbol, "side": s.side,
                                                         "rule": s.rule_id, "price": round(s.price, 4), "reason": s.reason,
                                                         "red_flags": s.red_flags,
                                                         "news": [n["title"] for n in heads.get(s.symbol, [])[:5]]})
    for line in exec_lines:
        append_log(state_path.parent / "orders.jsonl", {"ts": now.isoformat(), "mode": mode, "dry_run": dry_run, "result": line})

    if fired:
        buys = sum(s.side == BUY for s in fired)
        flagged = sum(bool(s.red_flags) for s in fired)
        title = f"📈 {len(fired)} señal(es): {buys} compra, {len(fired) - buys} venta" + (f" · ⚠️ {flagged}" if flagged else "")
        per = int(ncfg.get("per_signal", 2))
        parts, shown = [], set()
        for s in fired:
            part = f"{'🟢' if s.side == BUY else '🔴'} {s.side} {labels[s.symbol]} @ {s.price:.{2 if s.price >= 1 else 4}f}\n   {s.reason}"
            for f in s.red_flags:
                part += f"\n   ⚠️ ALERTA ROJA {f}"
            # Sin titulares revisados no se puede afirmar "sin alertas rojas": no se marca como señal muy clara.
            if heads.get(s.symbol) and s.symbol in frames and clear_signal(
                    frames[s.symbol].Close, frames[s.symbol].High, s, s.red_flags, items[s.symbol]):
                drop, top, _ = clear_limits(items[s.symbol])
                part += (f"\n   🎯 SEÑAL MUY CLARA: caída ≥ {drop * 100:.0f} % y RSI ≤ {top:.0f} a la vez, sin alertas rojas. "
                         "Podrías comprar en tu cuenta real; la decisión es tuya (el agente no compra).")
            why = clear_sell(frames[s.symbol].Close, s, s.red_flags) if cfg.get("clear_sell") and s.symbol in frames else None
            if why:
                part += f"\n   🎯 VENTA MUY CLARA: {why}. La decisión es tuya."
            if heads.get(s.symbol) and s.symbol not in shown:
                part += "\n" + news.format_headlines(heads[s.symbol][:per])
                shown.add(s.symbol)
            elif not heads.get(s.symbol) and s.side == BUY:
                # Sin titulares no hay verificación: no decir "sin alertas rojas" como si fuera un hecho.
                part += "\n   ℹ️ Sin titulares revisados: no verificado, mira las noticias antes de decidir."
            parts.append(part)
        body = "\n".join(parts)
        if exec_lines:
            body += f"\n\nÓrdenes ({'cartera simulada' if paper else mode}{', simulación' if dry_run else ''}):\n" + "\n".join(exec_lines)
        if errors:
            body += "\n\nAvisos:\n" + "\n".join(errors)
        body += f"\n\n{now.strftime('%Y-%m-%d %H:%M UTC')}"
        print(title + "\n" + body)
        send(title, body, urgent=any(s.side != BUY for s in fired) or bool(exec_lines))
    else:
        print(f"Sin señales nuevas ({ok}/{len(cfg['watchlist'])} valores analizados).")
    for e in errors:
        print(f"[error] {e}")
    for sym, why in stale.items():
        print(f"[espera] {sym}: {why}")

    save_state(state_path, state)
    return 1 if ok == 0 and not stale else 0  # falla el job (y GitHub avisa por correo) si no hay datos de nada


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--state", default="state/state.json")
    ap.add_argument("--dry-run", action="store_true", help="no envía órdenes, solo las simula")
    ap.add_argument("--test-notify", action="store_true", help="envía una notificación de prueba y sale")
    a = ap.parse_args()
    if a.test_notify:
        used = notify.send("✅ Prueba del agente de alertas", "Si lees esto, las notificaciones funcionan.")
        print("Enviado por:", ", ".join(used) or "ningún canal configurado")
        return
    sys.exit(run(Path(a.config), Path(a.state), a.dry_run))


if __name__ == "__main__":
    main()
