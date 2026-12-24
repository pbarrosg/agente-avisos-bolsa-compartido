"""Titulares recientes de un valor: Google Noticias (RSS, en español) y Yahoo Finance."""
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus

import requests

UA = {"User-Agent": "Mozilla/5.0 (trading-alerts)"}


def query_for(item: dict) -> str:
    """Texto de búsqueda: news_query del config o el nombre sin coletillas."""
    if item.get("news_query"):
        return item["news_query"]
    name = item.get("name") or item["symbol"]
    name = re.sub(r"\(.*?\)", "", name)
    name = re.sub(r"\b(Class [A-Z]|Inc\.?|Corp\.?|plc|SA|S\.A\.|N\.V\.|AG|SE|& Co)\b", "", name, flags=re.I)
    return re.sub(r"\s+", " ", name).strip()


def parse_google_rss(xml_text: str) -> list[dict]:
    out = []
    for it in ET.fromstring(xml_text).iter("item"):
        title = (it.findtext("title") or "").strip()
        source = (it.findtext("source") or "").strip()
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        try:
            ts = parsedate_to_datetime(it.findtext("pubDate"))
        except Exception:
            continue
        out.append({"ts": ts, "title": title, "source": source or "Google News"})
    return out


def google_news(query: str, days: int, timeout: int = 10) -> list[dict]:
    url = f"https://news.google.com/rss/search?q={quote_plus(f'{query} when:{days}d')}&hl=es&gl=ES&ceid=ES:es"
    r = requests.get(url, headers=UA, timeout=timeout)
    r.raise_for_status()
    return parse_google_rss(r.text)


def parse_yahoo(items: list) -> list[dict]:
    out = []
    for n in items or []:
        c = n.get("content", n)
        title = c.get("title")
        when = c.get("pubDate") or c.get("displayTime") or c.get("providerPublishTime")
        if not title or not when:
            continue
        try:
            ts = (datetime.fromtimestamp(when, timezone.utc) if isinstance(when, (int, float))
                  else datetime.fromisoformat(str(when).replace("Z", "+00:00")))
        except Exception:
            continue
        prov = c.get("provider") or {}
        out.append({"ts": ts, "title": title, "source": prov.get("displayName") if isinstance(prov, dict) else c.get("publisher", "Yahoo")})
    return out


def yahoo_news(symbol: str) -> list[dict]:
    import yfinance as yf
    return parse_yahoo(yf.Ticker(symbol).get_news(count=10))


def headlines(item: dict, days: int = 7, limit: int = 2, now: datetime | None = None,
              google=google_news, yahoo=yahoo_news) -> list[dict]:
    """Titulares más recientes (deduplicados) de los últimos `days` días. Nunca lanza excepciones."""
    now = now or datetime.now(timezone.utc)
    found = []
    for name, call in (("google", lambda: google(query_for(item), days)), ("yahoo", lambda: yahoo(item["symbol"]))):
        try:
            found += call()
        except Exception as e:
            print(f"[news] {item['symbol']} {name}: {e}")
    seen, out = set(), []
    for n in sorted(found, key=lambda n: n["ts"], reverse=True):
        key = re.sub(r"\W+", "", n["title"].lower())[:60]
        if n["ts"] < now - timedelta(days=days) or key in seen:
            continue
        seen.add(key)
        out.append(n)
        if len(out) >= limit:
            break
    return out


def format_headlines(news: list[dict], width: int = 110) -> str:
    lines = []
    for n in news:
        t = n["title"] if len(n["title"]) <= width else n["title"][: width - 1] + "…"
        lines.append(f"   📰 {n['ts'].strftime('%d/%m')} {n['source']}: {t}")
    return "\n".join(lines)


# Expresiones que suelen indicar un problema de la propia empresa (no del mercado en general).
RED_FLAGS = [
    # español
    "rebaja previsiones", "rebaja sus previsiones", "recorta previsiones", "recorta sus previsiones",
    "rebaja su previsión", "recorta su previsión", "rebaja la previsión", "empeora sus previsiones",
    "profit warning", "advertencia sobre beneficios", "bajo investigación", "abre una investigación",
    "investiga a", "expediente sancionador", "multa", "sanción", "fraude", "irregularidades contables",
    "demanda judicial", "demandada", "querella", "quiebra", "concurso de acreedores", "preconcurso",
    "suspende el dividendo", "recorta el dividendo", "elimina el dividendo", "rebaja de rating",
    "rebaja la recomendación", "rebaja su recomendación", "ampliación de capital", "dimite", "dimisión",
    "despide", "ere ", "retirada del mercado", "pérdidas récord", "entra en pérdidas",
    "menos que este año", "menos que el año pasado", "ingresos por debajo", "ventas por debajo",
    "por debajo de lo esperado", "por debajo de lo previsto", "por debajo de las previsiones",
    "peor de lo esperado", "peores de lo esperado", "decepciona", "decepcionan",
    # inglés
    "profit warning", "cuts guidance", "lowers guidance", "cut guidance", "guidance cut", "slashes guidance",
    "cuts outlook", "lowers outlook", "cuts forecast", "lowers forecast", "downgrade", "downgraded",
    "below expectations", "below estimates", "misses estimates", "misses expectations", "lowers 2027",
    "lower revenue", "revenue decline", "sales decline", "weaker than expected",
    "soft 2027 outlook", "soft outlook", "weak outlook", "soft guidance", "weak guidance",
    "investigation", "probe", "subpoena", "lawsuit", "sued", "fraud", "sec charges", "doj ",
    "bankruptcy", "chapter 11", "dividend cut", "cuts dividend", "suspends dividend", "recall",
    "resigns", "steps down", "layoffs", "delisting", "restatement", "accounting irregularities",
    "short seller", "short report",
    # operaciones corporativas: una fusión o salida de bolsa no es una caída "barata" sin más
    "fusión por absorción", "retira de bolsa", "salida del ibex", "exclusión del ibex",
    "hackeo", "hackeado", "hacked", "exploit",
    "merger", "takeover", "to be acquired", "delist",
]


def mentions(item: dict, title: str) -> bool:
    """¿El titular habla de la propia empresa? (nombre, primera palabra del nombre o ticker)."""
    t = title.lower()
    words = [query_for({**item, "news_query": None}).lower()]
    words.append(words[0].split()[0] if words[0] else "")
    words.append(str(item.get("search") or item["symbol"].split(".")[0]).lower())
    return any(w and len(w) >= 3 and re.search(rf"\b{re.escape(w)}\b", t) for w in words)


def red_flags(item: dict, news: list[dict]) -> list[str]:
    """Titulares sobre la propia empresa que contienen alguna expresión de alerta roja."""
    out = []
    for n in news:
        t = n["title"].lower()
        # Palabra completa: "ere" no debe coincidir dentro de "there" ni "doj" dentro de otra palabra.
        hit = next((f for f in RED_FLAGS if re.search(r"(?<!\w)" + re.escape(f.strip()) + r"(?!\w)", t)), None)
        if hit and mentions(item, n["title"]):
            out.append(f"«{hit.strip()}» en: {n['title']}")
    return out
