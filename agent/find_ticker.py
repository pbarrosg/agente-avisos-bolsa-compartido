"""Busca el ticker de Trading 212:  python -m agent.find_ticker ASML [demo|live]"""
import sys

from .broker import Trading212


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    q = sys.argv[1].lower()
    t = Trading212.from_env(sys.argv[2] if len(sys.argv) > 2 else "demo")
    if not t:
        sys.exit("Falta la variable de entorno T212_API_KEY")
    for i in t.instruments():
        if q in i.get("ticker", "").lower() or q in i.get("name", "").lower() or q == str(i.get("isin", "")).lower():
            print(f"{i['ticker']:<16} {i.get('isin', ''):<14} {i.get('currencyCode', ''):<4} {i.get('name', '')}")


if __name__ == "__main__":
    main()
