"""Cliente mínimo de la API pública de Trading 212 (v0)."""
import base64
import os
import time

import requests


class T212Error(RuntimeError):
    pass


class Trading212:
    def __init__(self, env: str, api_key: str, api_secret: str | None = None, timeout: int = 20):
        if env not in ("demo", "live"):
            raise ValueError("env debe ser 'demo' o 'live'")
        self.env = env
        self.base = f"https://{env}.trading212.com/api/v0"
        if api_secret:  # claves nuevas: ID + secreto con HTTP Basic
            token = base64.b64encode(f"{api_key}:{api_secret}".encode()).decode()
            auth = f"Basic {token}"
        else:  # claves antiguas: la clave tal cual
            auth = api_key
        self.s = requests.Session()
        self.s.headers.update({"Authorization": auth, "Content-Type": "application/json"})
        self.timeout = timeout

    @classmethod
    def from_env(cls, env: str, prefix: str = "T212") -> "Trading212 | None":
        """Lee {prefix}_API_KEY / {prefix}_API_SECRET (T212 = cuenta real, T212_DEMO = práctica)."""
        key = os.getenv(f"{prefix}_API_KEY")
        if not key:
            return None
        return cls(env, key, os.getenv(f"{prefix}_API_SECRET") or None)

    def _req(self, method: str, path: str, **kw):
        for attempt in range(3):
            r = self.s.request(method, self.base + path, timeout=self.timeout, **kw)
            if r.status_code == 429 and attempt < 2:  # límite de peticiones
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise T212Error(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
            return r.json() if r.content else None

    def cash(self) -> dict:
        return self._req("GET", "/equity/account/cash")

    def positions(self) -> dict[str, dict]:
        """{ticker_t212: {quantity, averagePrice, currentPrice, ppl, ...}}"""
        return {p["ticker"]: p for p in self._req("GET", "/equity/portfolio")}

    def instruments(self) -> list[dict]:
        return self._req("GET", "/equity/metadata/instruments")

    def market_order(self, ticker: str, quantity: float) -> dict:
        """quantity > 0 compra, < 0 vende."""
        return self._req("POST", "/equity/orders/market", json={"ticker": ticker, "quantity": quantity})
