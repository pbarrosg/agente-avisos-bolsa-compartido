from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from agent.indicators import rsi
from agent.main import run
from agent.rules import evaluate

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)
NO_NEWS = lambda *a, **k: []  # noqa: E731


def frame(closes):
    c = pd.Series(closes, dtype=float, index=pd.date_range("2024-01-01", periods=len(closes)))
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1000})


def test_rsi_extremes():
    assert rsi(pd.Series(range(1, 60), dtype=float)).iloc[-1] == 100
    assert rsi(pd.Series(range(60, 1, -1), dtype=float)).iloc[-1] < 5


def test_rules_basic():
    df = frame([100] * 260 + [90])  # -10 % hoy
    res = {k.split("(")[0]: v for k, v in evaluate("X", df, [
        {"type": "price_below", "value": 95}, {"type": "price_above", "value": 95},
        {"type": "day_drop", "value": 5}, {"type": "drop_from_high", "value": 5},
        {"type": "cross_below_sma", "period": 50},
        {"type": "stop_loss", "value": 8}, {"type": "take_profit", "value": 8},
    ], position={"averagePrice": 100, "quantity": 3}).items()}
    assert res["price_below"][0] and not res["price_above"][0]
    assert res["day_drop"][0] and res["drop_from_high"][0] and res["cross_below_sma"][0]
    assert res["stop_loss"][0] and not res["take_profit"][0]
    assert res["price_below"][1].side == "COMPRA" and res["stop_loss"][1].side == "VENTA"


def test_golden_cross():
    closes = list(np.linspace(200, 100, 250)) + list(np.linspace(100, 400, 120))
    df = frame(closes)
    hits = [i for i in range(220, len(df)) if evaluate("X", df.iloc[: i + 1], [{"type": "golden_cross"}])["golden_cross"][0]]
    assert len(hits) == 1


def test_unknown_rule():
    with pytest.raises(ValueError):
        evaluate("X", frame([1, 2, 3]), [{"type": "nope"}])


class FakeBroker:
    env = "demo"

    def __init__(self, positions=None, free=10_000):
        self._pos, self._free, self.orders = positions or {}, free, []

    def positions(self):
        return self._pos

    def cash(self):
        return {"free": self._free}

    def market_order(self, t, q):
        self.orders.append((t, q))
        return {"id": len(self.orders), "status": "NEW"}


def setup(tmp_path, execution, rules, default_rules=()):
    cfg = {"remind_hours": 24, "default_rules": list(default_rules), "execution": execution,
           "watchlist": [{"symbol": "AAA", "t212": "AAA_US_EQ", "rules": rules}]}
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg))
    return tmp_path / "config.yaml", tmp_path / "state" / "state.json"


def go(cfg, st, df, broker, now=NOW, dry=False):
    sent = []
    rc = run(cfg, st, dry, fetch=lambda s: df, broker=broker, exec_broker=broker, now=now, get_news=NO_NEWS,
             send=lambda t, b, urgent: sent.append((t, b)))
    return rc, sent


def test_edge_trigger_and_reminder(tmp_path):
    cfg, st = setup(tmp_path, {"mode": "off"}, [{"type": "price_below", "value": 95}])
    df, b = frame([100] * 30 + [90]), FakeBroker()
    assert len(go(cfg, st, df, b)[1]) == 1
    assert len(go(cfg, st, df, b, NOW + timedelta(minutes=15))[1]) == 0       # sin spam
    assert len(go(cfg, st, df, b, NOW + timedelta(hours=25))[1]) == 1         # recordatorio
    go(cfg, st, frame([100] * 31), b, NOW + timedelta(hours=26))               # deja de cumplirse
    assert len(go(cfg, st, df, b, NOW + timedelta(hours=27))[1]) == 1         # se rearma


def test_execution_buy_with_limits(tmp_path):
    exe = {"mode": "demo", "default_amount": 1000, "max_order_value": 500, "max_orders_per_day": 1, "quantity_decimals": 2}
    cfg, st = setup(tmp_path, exe, [{"type": "price_below", "value": 95, "execute": True},
                                    {"type": "day_drop", "value": 5, "execute": True}])
    b = FakeBroker()
    _, sent = go(cfg, st, frame([100] * 30 + [90]), b)
    assert b.orders == [("AAA_US_EQ", 5.55)]                     # 500 / 90, truncado
    assert "max_orders_per_day" in sent[0][1]


def test_execution_off_and_live_guard(tmp_path):
    for exe in ({"mode": "off"}, {"mode": "live", "confirm_real_money": False}):
        cfg, st = setup(tmp_path, exe, [{"type": "price_below", "value": 95, "execute": True}])
        if st.exists():
            st.unlink()
        b = FakeBroker()
        go(cfg, st, frame([100] * 30 + [90]), b)
        assert b.orders == []


def test_stop_loss_sell_only_with_position(tmp_path):
    exe = {"mode": "demo", "max_order_value": 10_000, "max_orders_per_day": 3}
    cfg, st = setup(tmp_path, exe, [], [{"type": "stop_loss", "value": 8, "execute": True, "sell_fraction": 0.5}])
    b = FakeBroker()
    assert go(cfg, st, frame([100] * 30 + [90]), b)[1] == []               # sin posición: nada
    b = FakeBroker({"AAA_US_EQ": {"quantity": 4, "averagePrice": 100}})
    go(cfg, st, frame([100] * 30 + [90]), b)
    assert b.orders == [("AAA_US_EQ", -2.0)]


def test_dry_run_sends_nothing(tmp_path):
    cfg, st = setup(tmp_path, {"mode": "demo", "default_amount": 200, "max_order_value": 500}, [{"type": "price_below", "value": 95, "execute": True}])
    b = FakeBroker()
    _, sent = go(cfg, st, frame([100] * 30 + [90]), b, dry=True)
    assert b.orders == [] and "simulada" in sent[0][1]


def test_repo_config_is_valid(tmp_path):
    cfg = yaml.safe_load(Path("config.yaml").read_text())
    df = frame(list(np.linspace(100, 300, 300)))
    for item in cfg["watchlist"]:
        evaluate(item["symbol"], df, cfg["default_rules"] + item["rules"])
    assert cfg["execution"]["mode"] in ("off", "demo", "paper"), "modo live: cambiar este test conscientemente"


def test_pnl_uses_t212_price():
    df = frame([100] * 30 + [100])  # Yahoo dice 100, pero T212 dice 80 (otra divisa/cotización)
    res = evaluate("X", df, [{"type": "stop_loss", "value": 10}], position={"averagePrice": 100, "currentPrice": 80})
    assert res["stop_loss"][0]


def test_config_t212_tickers_exist():
    import json
    cat = Path("analysis/t212_instruments.json")
    if not cat.exists():
        pytest.skip("sin catálogo de Trading 212")
    tickers = {i["ticker"] for i in json.loads(cat.read_text())}
    cfg = yaml.safe_load(Path("config.yaml").read_text())
    bad = [i["t212"] for i in cfg["watchlist"] if i.get("t212") and i["t212"] not in tickers]
    assert not bad, f"tickers de Trading 212 inexistentes: {bad}"


def test_state_pruned_when_rule_removed(tmp_path):
    import json
    cfg, st = setup(tmp_path, {"mode": "off"}, [{"type": "price_below", "value": 95}])
    go(cfg, st, frame([100] * 30 + [90]), FakeBroker())
    assert json.loads(st.read_text())["rules"]
    cfg, st = setup(tmp_path, {"mode": "off"}, [{"type": "price_below", "value": 80}])
    go(cfg, st, frame([100] * 30 + [90]), FakeBroker())
    assert json.loads(st.read_text())["rules"] == {}


def test_demo_executes_on_demo_account_but_alerts_on_real(tmp_path):
    exe = {"mode": "demo", "default_amount": 200, "max_order_value": 500, "max_orders_per_day": 3}
    cfg, st = setup(tmp_path, exe, [{"type": "price_below", "value": 95, "execute": True}],
                    [{"type": "stop_loss", "value": 8}])
    real, demo = FakeBroker({"AAA_US_EQ": {"quantity": 1, "averagePrice": 100}}), FakeBroker()
    sent = []
    run(cfg, st, False, fetch=lambda s: frame([100] * 30 + [90]), broker=real, exec_broker=demo, now=NOW,
        send=lambda t, b, urgent: sent.append(b), get_news=NO_NEWS)
    assert real.orders == [] and demo.orders == [("AAA_US_EQ", 2.22)]
    assert "stop" in sent[0]  # el stop-loss se evalúa sobre la posición real


def test_position_rules_per_account(tmp_path):
    exe = {"mode": "demo", "default_amount": 200, "max_order_value": 10_000, "max_orders_per_day": 5}
    cfg, st = setup(tmp_path, exe, [], [{"type": "stop_loss", "value": 8, "execute": True}])
    real = FakeBroker({"AAA_US_EQ": {"quantity": 1, "averagePrice": 100}})
    demo = FakeBroker({"AAA_US_EQ": {"quantity": 3, "averagePrice": 100}})
    sent = []
    run(cfg, st, False, fetch=lambda s: frame([100] * 30 + [90]), broker=real, exec_broker=demo, now=NOW,
        send=lambda t, b, urgent: sent.append(b), get_news=NO_NEWS)
    assert real.orders == [] and demo.orders == [("AAA_US_EQ", -3.0)]  # vende solo en práctica
    assert sent[0].count("stop -8") == 2 and "[cuenta práctica]" in sent[0]  # avisa de ambas


def test_real_stop_does_not_sell_demo(tmp_path):
    exe = {"mode": "demo", "max_order_value": 10_000}
    cfg, st = setup(tmp_path, exe, [], [{"type": "stop_loss", "value": 8, "execute": True}])
    real = FakeBroker({"AAA_US_EQ": {"quantity": 1, "averagePrice": 100}})
    demo = FakeBroker({"AAA_US_EQ": {"quantity": 3, "averagePrice": 80}})  # en práctica va ganando
    run(cfg, st, False, fetch=lambda s: frame([100] * 30 + [90]), broker=real, exec_broker=demo, now=NOW,
        send=lambda t, b, urgent: None, get_news=NO_NEWS)
    assert demo.orders == []


def test_reminder_does_not_execute_again(tmp_path):
    exe = {"mode": "demo", "default_amount": 100, "max_order_value": 500, "max_orders_per_day": 5}
    cfg, st = setup(tmp_path, exe, [{"type": "price_below", "value": 95, "execute": True}])
    b = FakeBroker()
    go(cfg, st, frame([100] * 30 + [90]), b)
    _, sent = go(cfg, st, frame([100] * 30 + [90]), b, NOW + timedelta(hours=25))
    assert len(b.orders) == 1 and "recordatorio" in sent[0][1]


def test_gbx_amount_in_pence(tmp_path):
    exe = {"mode": "demo", "default_amount": 200, "max_order_value": 300, "max_orders_per_day": 5}
    cfg, st = setup(tmp_path, exe, [{"type": "price_below", "value": 15000, "execute": True}])
    data = yaml.safe_load(cfg.read_text())
    data["watchlist"][0]["currency"] = "GBX"
    cfg.write_text(yaml.safe_dump(data))
    b = FakeBroker()
    go(cfg, st, frame([15000] * 30 + [14000]), b)
    assert b.orders == [("AAA_US_EQ", 1.42)]  # 200 £ = 20.000 p / 14.000 p


def test_bootstrap_demo_buys_recent_crossings(tmp_path, monkeypatch):
    from agent import bootstrap_demo
    monkeypatch.chdir(tmp_path)
    cfg = {"execution": {"mode": "demo", "default_amount": 100, "max_order_value": 300},
           "watchlist": [
               {"symbol": "NEW", "t212": "NEW_EQ", "rules": [{"type": "drop_from_high", "value": 20, "execute": True}]},
               {"symbol": "OLD", "t212": "OLD_EQ", "rules": [{"type": "drop_from_high", "value": 20, "execute": True}]},
               {"symbol": "HELD", "t212": "HELD_EQ", "rules": [{"type": "drop_from_high", "value": 20, "execute": True}]},
           ]}
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg))
    data = {"NEW": frame([100] * 100 + [75] * 3), "OLD": frame([100] * 100 + [75] * 60), "HELD": frame([100] * 100 + [75] * 3)}
    b = FakeBroker({"HELD_EQ": {"quantity": 1}})
    bootstrap_demo.main([], fetch=lambda s: data[s], broker=b, send=lambda *a, **k: None)
    assert b.orders == [("NEW_EQ", 1.33)]


RSS = """<rss><channel>
<item><title>Inditex dispara sus ventas - Expansión</title><source>Expansión</source>
<pubDate>Wed, 02 Dec 2026 08:00:00 GMT</pubDate></item>
<item><title>Inditex dispara sus ventas - Cinco Días</title><source>Cinco Días</source>
<pubDate>Wed, 02 Dec 2026 07:00:00 GMT</pubDate></item>
<item><title>Noticia vieja - El País</title><source>El País</source>
<pubDate>Mon, 02 Nov 2026 08:00:00 GMT</pubDate></item>
</channel></rss>"""


def test_news_parse_dedupe_and_age():
    from agent import news
    item = {"symbol": "ITX.MC", "name": "Inditex (Industria de Diseno Textil)"}
    assert news.query_for(item) == "Inditex"
    yahoo = [{"content": {"title": "Inditex beats estimates", "pubDate": "2026-12-03T10:00:00Z",
                          "provider": {"displayName": "Reuters"}}}]
    h = news.headlines(item, 7, 5, now=NOW, google=lambda q, d: news.parse_google_rss(RSS),
                       yahoo=lambda s: news.parse_yahoo(yahoo))
    assert [n["title"] for n in h] == ["Inditex beats estimates", "Inditex dispara sus ventas"]
    assert h[1]["source"] == "Expansión"
    assert "📰 03/12 Reuters" in news.format_headlines(h)


def test_news_failure_never_breaks():
    from agent import news
    def boom(*a):
        raise RuntimeError("sin red")
    assert news.headlines({"symbol": "X"}, google=boom, yahoo=boom) == []


def test_alert_includes_headlines(tmp_path):
    from datetime import datetime as dt
    cfg, st = setup(tmp_path, {"mode": "off"}, [{"type": "price_below", "value": 95}])
    sent = []
    fake = lambda item, d, n: [{"ts": dt(2026, 12, 3, tzinfo=timezone.utc), "title": "Titular", "source": "Fuente"}]  # noqa: E731
    run(cfg, st, False, fetch=lambda s: frame([100] * 30 + [90]), broker=FakeBroker(), now=NOW,
        send=lambda t, b, urgent: sent.append(b), get_news=fake)
    assert "📰 03/12 Fuente: Titular" in sent[0]


def test_red_flag_blocks_demo_buy(tmp_path):
    from datetime import datetime as dt
    exe = {"mode": "demo", "default_amount": 100, "max_order_value": 500, "max_orders_per_day": 5}
    cfg, st = setup(tmp_path, exe, [{"type": "price_below", "value": 95, "execute": True}])
    data = yaml.safe_load(cfg.read_text())
    data["watchlist"][0]["name"] = "Acme"
    cfg.write_text(yaml.safe_dump(data))
    bad = lambda item, d, n: [{"ts": dt(2026, 12, 3, tzinfo=timezone.utc), "title": "Acme cuts guidance again", "source": "R"},  # noqa: E731
                              {"ts": dt(2026, 12, 3, tzinfo=timezone.utc), "title": "Rival Corp downgraded", "source": "R"}]
    b, sent = FakeBroker(), []
    run(cfg, st, False, fetch=lambda s: frame([100] * 30 + [90]), broker=b, exec_broker=b, now=NOW,
        send=lambda t, body, urgent: sent.append((t, body)), get_news=bad)
    assert b.orders == []
    assert "⚠️ 1" in sent[0][0] and "cuts guidance" in sent[0][1] and "bloqueada" in sent[0][1]
    assert "Rival" not in sent[0][1].split("ALERTA ROJA")[1].split("\n")[0]  # otra empresa: no cuenta


def test_senal_muy_clara_solo_con_caida_y_rsi_sobrevendido():
    import pandas as pd
    from agent.main import clear_signal
    from agent.rules import BUY, Signal

    sig = Signal("X", "drop_from_high(value=20)", BUY, "", 0.0)
    # Máximo 100, luego caída continua hasta 70 (-30 %): RSI muy bajo
    caida = pd.Series([100 - i * 0.5 for i in range(61)] + [70.0] * 5)
    high = caida + 1
    assert clear_signal(caida, high, sig, []) is True
    # Con una alerta roja en noticias ya no es "muy clara"
    assert clear_signal(caida, high, sig, ["«multa» en: X"]) is False
    # Si no hay caída suficiente (-5 %), no
    suave = pd.Series([100.0] * 60 + [95.0])
    assert clear_signal(suave, suave + 1, sig, []) is False
    # Una venta nunca cuenta como compra muy clara
    venta = Signal("X", "x", "VENTA", "", 0.0)
    assert clear_signal(caida, high, venta, []) is False


def test_clave_de_regla_no_depende_del_umbral():
    from agent.rules import rule_id
    assert rule_id({"type": "drop_from_high", "value": 20}) == rule_id({"type": "drop_from_high", "value": 30})


def test_no_hay_reglas_repetidas_por_valor_en_el_config():
    # Si un valor tuviera dos reglas del mismo tipo, sus claves colisionarían.
    cfg = yaml.safe_load(open(Path(__file__).resolve().parent.parent / "config.yaml", encoding="utf-8"))
    for item in cfg["watchlist"]:
        tipos = [r["type"] for r in (cfg.get("default_rules") or []) + (item.get("rules") or [])]
        assert len(tipos) == len(set(tipos)), item["symbol"]


def test_histeresis_mantiene_activa_una_caida_que_oscila_en_el_umbral():
    from agent.main import hysteresis_rules
    rules = [{"type": "drop_from_high", "value": 30}, {"type": "rsi_below", "value": 30}]
    # Sin estado previo: se usa el umbral normal
    assert hysteresis_rules(rules, {"rules": {}}, "X")[0]["value"] == 30
    # Ya activa: el umbral baja 2 puntos, así que una caída de 29 % sigue contando
    assert hysteresis_rules(rules, {"rules": {"X|drop_from_high": {}}}, "X")[0]["value"] == 28
    # La regla RSI no cambia
    assert hysteresis_rules(rules, {"rules": {"X|drop_from_high": {}}}, "X")[1]["value"] == 30


def test_una_sola_compra_por_valor_y_dia_en_practica():
    from agent.main import execute
    from agent.rules import BUY, Signal
    broker = FakeBroker()
    now = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)
    cfg = {"default_amount": 100, "max_order_value": 300, "max_orders_per_day": 5, "quantity_decimals": 2}
    rule = {"type": "drop_from_high", "value": 30, "execute": True}
    s1 = Signal("GOOGL", "drop_from_high", BUY, "", 100.0, rule=rule, t212="GOOGL_US_EQ", currency="USD")
    s2 = Signal("GOOGL", "drop_from_high", BUY, "", 100.0, rule=rule, t212="GOOGL_US_EQ", currency="USD")
    state = {"orders": {}, "rules": {}}
    lines = execute([s1, s2], broker, {}, cfg, state, now, dry_run=False)
    assert len(broker.orders) == 1
    assert any("ya se compró hoy" in l for l in lines)


def test_histeresis_rsi_mantiene_activa_una_senal_que_oscila_en_30():
    from agent.main import hysteresis_rules
    rules = [{"type": "rsi_below", "value": 30}]
    assert hysteresis_rules(rules, {"rules": {}}, "X")[0]["value"] == 30
    assert hysteresis_rules(rules, {"rules": {"X|rsi_below": {}}}, "X")[0]["value"] == 32


def test_alerta_roja_no_coincide_con_subcadenas_como_ere_en_there():
    from agent.news import red_flags
    item = {"symbol": "PFE", "name": "Pfizer", "news_query": "Pfizer"}
    noticias = [{"title": "Is There A Risk Pfizer Stock Holders Are Missing?"}]
    assert red_flags(item, noticias) == []


def test_alerta_roja_sigue_detectando_expresion_completa():
    from agent.news import red_flags
    item = {"symbol": "PFE", "name": "Pfizer", "news_query": "Pfizer"}
    noticias = [{"title": "Pfizer despide a 500 empleados"}]
    assert any("despide" in f for f in red_flags(item, noticias))


def test_alerta_roja_detecta_rebaja_de_ventas_de_pfizer_2027():
    from agent.news import red_flags
    item = {"symbol": "PFE", "name": "Pfizer", "news_query": "Pfizer"}
    noticias = [{"title": "Pfizer prevé ventas de hasta $61,000 millones en 2027, menos que este año, por patentes que vencen"}]
    assert red_flags(item, noticias)


def test_alerta_roja_no_marca_una_prevision_positiva():
    from agent.news import red_flags
    item = {"symbol": "PFE", "name": "Pfizer", "news_query": "Pfizer"}
    noticias = [{"title": "Pfizer prevé crecer en 2027 gracias a nuevos fármacos"}]
    assert red_flags(item, noticias) == []


def test_alerta_roja_detecta_titular_real_de_pfizer_con_previsiones_flojas():
    from agent.news import red_flags
    item = {"symbol": "PFE", "name": "Pfizer", "news_query": "Pfizer"}
    noticias = [{"title": "PFE Down 5% on Soft 2027 Outlook, Expects $5B Hit From Patent Losses"}]
    assert red_flags(item, noticias)


def test_alerta_roja_detecta_fusion_por_absorcion():
    from agent import news
    item = {"symbol": "ANA.MC", "name": "Acciona", "search": "ANA"}
    flags = news.red_flags(item, [{"title": "Acciona absorberá Acciona Energía y la retira de Bolsa"}])
    assert flags and "retira de bolsa" in flags[0]
    # Absorber una filial no es malo para quien absorbe (caso real de CaixaBank).
    assert not news.red_flags({"symbol": "CABK.MC", "name": "CaixaBank"},
                              [{"title": "CaixaBank absorberá participadas y parte de la plantilla de su filial"}])


def madrid(*days):
    idx = pd.DatetimeIndex(days).tz_localize("Europe/Madrid")
    return pd.DataFrame({"Close": 1.0}, index=idx)


def test_cierre_atrasado_se_detecta():
    from agent.data import StaleData, check_fresh
    martes = datetime(2026, 12, 22, 7, 0, tzinfo=timezone.utc)
    with pytest.raises(StaleData):  # caso real de Acerinox: faltaba el cierre del lunes 21
        check_fresh(madrid("2026-12-17", "2026-12-18"), martes)
    check_fresh(madrid("2026-12-18", "2026-12-21"), martes)
    check_fresh(madrid("2026-12-17", "2026-12-18"), datetime(2026, 12, 21, 7, 0, tzinfo=timezone.utc))  # lunes
    with pytest.raises(RuntimeError):
        check_fresh(madrid("2026-12-01"), martes)


def test_cierre_atrasado_no_avisa_ni_opera_ni_pierde_estado(tmp_path):
    import json
    from agent.data import StaleData
    cfg, st = setup(tmp_path, {"mode": "demo", "default_amount": 200},
                    [{"type": "drop_from_high", "value": 5, "execute": True}])
    b, sent = FakeBroker(), []
    kw = dict(broker=b, exec_broker=b, get_news=NO_NEWS, send=lambda t, body, urgent: sent.append(body))
    run(cfg, st, False, fetch=lambda s: frame([100] * 30 + [90]), now=NOW, **kw)
    before, orders, n = json.loads(st.read_text())["rules"], list(b.orders), len(sent)
    assert before

    def fetch(s):
        raise StaleData("falta el cierre")
    assert run(cfg, st, False, fetch=fetch, now=NOW + timedelta(days=2), **kw) == 0
    assert json.loads(st.read_text())["rules"] == before
    assert b.orders == orders and len(sent) == n


@pytest.mark.parametrize("titular,clara", [("AAA presenta un producto", True), ("AAA cuts guidance", False)])
def test_recordatorio_que_cumple_caida_y_rsi_revisa_noticias(tmp_path, titular, clara):
    cfg, st = setup(tmp_path, {"mode": "off"}, [{"type": "drop_from_high", "value": 5}])
    sent = []
    kw = dict(fetch=lambda s: frame([100] * 60 + list(np.linspace(99, 70, 20))), broker=FakeBroker(),
              get_news=lambda *a, **k: [{"title": titular, "source": "x", "ts": NOW}],
              send=lambda t, body, urgent: sent.append(body))
    run(cfg, st, False, now=NOW, **kw)
    run(cfg, st, False, now=NOW + timedelta(days=2), **kw)
    assert "(recordatorio)" in sent[1]
    assert ("SEÑAL MUY CLARA" in sent[1]) == clara
    assert ("ALERTA ROJA" in sent[1]) != clara


def test_plantilla_para_compartir_sale_limpia_y_apagada(tmp_path):
    import subprocess
    import sys
    raiz = Path(__file__).resolve().parent.parent
    if not (raiz / "plantilla").exists():
        pytest.skip("esta es una copia de la plantilla")
    dest = tmp_path / "kit"
    subprocess.run([sys.executable, raiz / "plantilla/exportar.py", dest], check=True)
    cfg = yaml.safe_load((dest / "config.yaml").read_text())
    assert cfg["execution"]["mode"] == "paper" and cfg["execution"]["confirm_real_money"] is False
    assert not cfg["mis_posiciones"] and sum(i.get("market") == "cripto" for i in cfg["watchlist"]) == 4
    assert [p.name for p in (dest / "state").iterdir()] == [".gitkeep"]
    wf = yaml.safe_load((dest / ".github/workflows/alerts.yml").read_text())
    assert "is_template" in wf["jobs"]["run"]["if"]
    assert wf[True]["schedule"] and "workflow_dispatch" in wf[True]  # YAML lee `on` como True
    texto = "\n".join(p.read_text() for p in dest.rglob("*") if p.is_file())
    assert "pba" "rrosg" not in texto  # partido: este mismo archivo va en la copia


# ------------------------------------------------ cartera simulada y posiciones a mano
def paper_run(tmp_path, closes, day=0, rules=None, item=None, titular="AAA presenta un producto", now=None, **extra):
    """Un ciclo con cartera simulada. AAA cotiza en dólares y 1 USD = 0,5 EUR."""
    cfg = {"remind_hours": 24, "clear_sell": True, "watchlist": [{"symbol": "AAA", "name": "AAA", "currency": "USD", **(item or {}),
           "rules": rules or [{"type": "drop_from_high", "value": 5, "execute": True},
                              {"type": "stop_loss", "value": 10, "execute": True},
                              {"type": "take_profit", "value": 20, "execute": True}]}],
           "execution": {"mode": "paper", "capital_simulado": 1000, "default_amount": 200, "max_order_value": 5000,
                         "max_orders_per_day": 5, "quantity_decimals": 6,
                         "comisiones": {"bolsa": {"fija": 1}, "cripto": {"porcentaje": 1}}}, **extra}
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg))
    sent = []
    rc = run(tmp_path / "config.yaml", tmp_path / "state" / "state.json", False, fetch=lambda s: frame(closes),
             fetch_fx=lambda s: frame([0.5]), now=now or NOW + timedelta(days=day),
             get_news=lambda *a, **k: [{"title": titular, "source": "x", "ts": NOW}],
             send=lambda t, b, urgent: sent.append(b))
    assert rc == 0
    f = tmp_path / "state" / "cartera_simulada.json"
    import json
    return "".join(sent), json.loads(f.read_text()) if f.exists() else None


def test_cartera_simulada_compra_y_vende_en_euros(tmp_path, monkeypatch):
    monkeypatch.delenv("T212_API_KEY", raising=False)
    msg, acc = paper_run(tmp_path, [100] * 60 + [80])
    assert "COMPRA AAA con dinero ficticio" in msg and "[cuenta práctica]" not in msg
    assert acc["posiciones"]["AAA"] == {"cantidad": 2.5, "precio_medio": pytest.approx(40)}  # 200 USD = 100 EUR
    assert acc["efectivo"] == pytest.approx(1000 - 100 - 1)
    msg, acc = paper_run(tmp_path, [100] * 60 + [80, 70], day=1)
    assert "[cartera simulada]" in msg and "pérdida -12.50 €" in msg and "VENTA MUY CLARA" not in msg
    assert acc["posiciones"] == {} and acc["efectivo"] == pytest.approx(1000 - 12.5 - 2)
    assert acc["realizado"] == pytest.approx(-12.5) and acc["comisiones"] == pytest.approx(2)


def test_comisiones_genericas_por_mercado_y_divisa(tmp_path):
    from agent.paper import PaperBroker
    items = {"E": {"currency": "EUR"}, "U": {"currency": "USD"}, "C": {"currency": "EUR", "market": "cripto"}}
    b = PaperBroker(tmp_path / "c.json", {"comisiones": {"bolsa": {"fija": 1, "porcentaje": 0.1, "cambio_divisa": 0.25},
                                                         "cripto": {"fija": 0, "porcentaje": 1}}}, items)
    assert [round(b._fee(k, 200), 2) for k in "EUC"] == [1.2, 1.7, 2.0]
    assert PaperBroker(tmp_path / "d.json", {}, items)._fee("U", 200) == 0


def test_venta_muy_clara(tmp_path, monkeypatch):
    monkeypatch.delenv("T212_API_KEY", raising=False)
    for n in "ab":
        (tmp_path / n).mkdir()
    paper_run(tmp_path / "a", [100] * 60 + [80])
    assert "VENTA MUY CLARA: has llegado a tu límite" in paper_run(tmp_path / "a", [100] * 60 + [80, 70], 1, titular="AAA cuts guidance")[0]
    paper_run(tmp_path / "b", [100] * 60 + [80])
    subida = [100] * 60 + [80] + list(np.linspace(81, 110, 30))
    assert "VENTA MUY CLARA: has llegado a tu objetivo" in paper_run(tmp_path / "b", subida, 1)[0]


def test_posiciones_a_mano_avisan_pero_no_operan(tmp_path, monkeypatch):
    monkeypatch.delenv("T212_API_KEY", raising=False)
    mias = [{"symbol": "AAA", "cantidad": 1, "precio_medio_eur": 50}, {"symbol": "AAA", "cantidad": 1, "precio_medio_eur": 70},
            {"symbol": "ZZZ", "cantidad": 1, "precio_medio_eur": 5}]
    msg, acc = paper_run(tmp_path, [100] * 61, mis_posiciones=mias)  # 100 USD = 50 EUR frente a 60 de media
    assert "[tu posición]" in msg and "-16.7 % vs precio medio 60.00" in msg
    assert "dinero ficticio" not in msg and acc is None
    assert "ZZZ no está en la lista" in msg


def test_fin_de_semana_solo_criptos(tmp_path, monkeypatch):
    monkeypatch.delenv("T212_API_KEY", raising=False)
    sabado = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
    assert paper_run(tmp_path, [100] * 60 + [80], now=sabado) == ("", None)
    msg, acc = paper_run(tmp_path, [100] * 60 + [80], now=sabado, item={"market": "cripto", "currency": "EUR"})
    assert acc["efectivo"] == pytest.approx(1000 - 200 - 2)


def test_senal_muy_clara_con_umbral_propio(tmp_path, monkeypatch):
    monkeypatch.delenv("T212_API_KEY", raising=False)
    closes = [100] * 60 + list(np.linspace(99, 70, 20))
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    assert "caída ≥ 20 % y RSI ≤ 30" in paper_run(tmp_path / "a", closes)[0]
    assert "MUY CLARA" not in paper_run(tmp_path / "b", closes, item={"clear_drop": 40, "clear_rsi": 25})[0]


def test_resumen_cartera_simulada(tmp_path, monkeypatch):
    from agent import paper
    monkeypatch.delenv("T212_API_KEY", raising=False)
    paper_run(tmp_path, [100] * 60 + [80])
    sent = []
    paper.main(tmp_path / "config.yaml", tmp_path / "state" / "state.json",
               fetch=lambda s: frame([0.5]) if s.endswith("=X") else frame([88]), send=lambda t, b: sent.append(b))
    assert "AAA: 110.00 € (+10.0 %)" in sent[0] and "Ahora: 1009.00 €" in sent[0]


def test_mensaje_largo_se_reparte_sin_perder_nada():
    from agent.notify import _split
    body = "\n".join(f"línea número {i} 📰" for i in range(500))
    parts = _split(body)
    assert len(parts) > 1 and max(len(p.encode()) for p in parts) <= 3800 and "\n".join(parts) == body
    assert _split("corto") == ["corto"]
