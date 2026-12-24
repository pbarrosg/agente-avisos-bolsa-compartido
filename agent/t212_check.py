"""Comprueba la conexión con Trading 212 y guarda el catálogo de instrumentos.

Uso: python -m agent.t212_check [--env live|demo] [--out analysis/t212_instruments.json]
"""
import argparse
import json
import os
import sys
from pathlib import Path

from .broker import Trading212


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", default=os.getenv("T212_ENV") or "live")
    ap.add_argument("--out", default="analysis/t212_instruments.json")
    ap.add_argument("--demo", action="store_true", help="cuenta de práctica (secretos T212_DEMO_*)")
    a = ap.parse_args()
    prefix = "T212_DEMO" if a.demo else "T212"
    if a.demo:
        a.env, a.out = "demo", ""
    t = Trading212.from_env(a.env, prefix)
    if not t:
        sys.exit(f"Falta el secreto {prefix}_API_KEY")
    print(f"Entorno: {a.env}  | autenticación: {'clave + secreto' if os.getenv(prefix + '_API_SECRET') else 'solo clave'}")
    ok = True
    for name, fn in (("efectivo", t.cash), ("posiciones", t.positions), ("instrumentos", t.instruments)):
        try:
            res = fn()
        except Exception as e:
            ok = False
            print(f"❌ {name}: {e}")
            continue
        if name == "efectivo":
            print(f"✅ efectivo: OK (campos: {', '.join(sorted(res))})")
        elif name == "posiciones":
            print(f"✅ posiciones: {len(res)}")
            for tk, pos in sorted(res.items()):
                avg, cur = pos.get("averagePrice") or 0, pos.get("currentPrice") or 0
                pct = (cur / avg - 1) * 100 if avg else 0
                print(f"   {tk:14} cant. {pos.get('quantity')}  medio {avg:.2f}  actual {cur:.2f}  ({pct:+.1f} %)  "
                      f"G/P {pos.get('ppl', 0):+.2f}")
        elif not a.out:
            print(f"✅ instrumentos: {len(res)}")
        else:
            keep = ("ticker", "shortName", "name", "isin", "currencyCode", "type", "workingScheduleId")
            slim = sorted(({k: i.get(k) for k in keep} for i in res), key=lambda i: i["ticker"])
            Path(a.out).parent.mkdir(parents=True, exist_ok=True)
            Path(a.out).write_text(json.dumps(slim, ensure_ascii=False, indent=0))
            print(f"✅ instrumentos: {len(slim)} guardados en {a.out}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
