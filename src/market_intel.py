"""
Módulo de Inteligencia de Mercado multi-fuente (100% APIs públicas gratuitas):
1. Alternative.me — Crypto Fear & Greed Index (sentimiento macro 0-100).
2. Binance Futuros (con respaldo global OKX) — Funding Rate, Ratio Long/Short de Top Traders
   y detección de riesgo de Short Squeeze / Long Squeeze.
"""

from __future__ import annotations

from email.utils import parsedate_to_datetime
import time
from typing import Dict, Optional, Tuple
import xml.etree.ElementTree as ET

import requests

BINANCE_FAPI = "https://fapi.binance.com"
OKX_API = "https://www.okx.com"
FNG_API = "https://api.alternative.me/fng/?limit=2"
RSS_FEEDS = [
    ("Cointelegraph ES", "https://es.cointelegraph.com/rss"),
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
]


class MarketIntelClient:
    def __init__(self, timeout: int = 8):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "BinanceSignalLab/2.0"})
        self.timeout = timeout
        self._cache: Dict[str, Tuple[float, object]] = {}

    def _get_cached(self, key: str, ttl: float) -> Optional[object]:
        entry = self._cache.get(key)
        if entry and (time.time() - entry[0]) < ttl:
            return entry[1]
        return None

    def _set_cached(self, key: str, value: object) -> None:
        self._cache[key] = (time.time(), value)

    def get_fear_and_greed(self) -> Dict[str, object]:
        """Obtiene el índice Crypto Fear & Greed desde Alternative.me (caché 15 min)."""
        cached = self._get_cached("fng", ttl=900.0)
        if cached is not None:
            return cached  # type: ignore[return-value]

        default = {"value": None, "label": "N/D", "label_es": "Sin datos", "prev_value": None}
        try:
            resp = self.session.get(FNG_API, timeout=self.timeout)
            if resp.status_code == 200:
                rows = resp.json().get("data", [])
                if rows:
                    val = int(rows[0]["value"])
                    lbl = str(rows[0]["value_classification"])
                    prev_val = int(rows[1]["value"]) if len(rows) > 1 else None
                    lbl_map = {
                        "Extreme Fear": "Miedo Extremo",
                        "Fear": "Miedo",
                        "Neutral": "Neutral",
                        "Greed": "Codicia",
                        "Extreme Greed": "Codicia Extrema",
                    }
                    out = {
                        "value": val,
                        "label": lbl,
                        "label_es": lbl_map.get(lbl, lbl),
                        "prev_value": prev_val,
                    }
                    self._set_cached("fng", out)
                    return out
        except Exception:
            pass
        return default

    def _binance_derivatives(self, symbol: str) -> Dict[str, Optional[float]]:
        """Consulta Funding Rate y Top Traders Long/Short Ratio en Binance Futuros."""
        funding: Optional[float] = None
        top_ls_ratio: Optional[float] = None
        top_long_pct: Optional[float] = None

        try:
            r1 = self.session.get(
                f"{BINANCE_FAPI}/fapi/v1/premiumIndex",
                params={"symbol": symbol},
                timeout=5,
            )
            if r1.status_code == 200:
                funding = float(r1.json().get("lastFundingRate", 0.0)) * 100.0
        except Exception:
            pass

        try:
            r2 = self.session.get(
                f"{BINANCE_FAPI}/futures/data/topLongShortAccountRatio",
                params={"symbol": symbol, "period": "1h", "limit": 1},
                timeout=5,
            )
            if r2.status_code == 200:
                arr = r2.json()
                if isinstance(arr, list) and arr:
                    top_ls_ratio = float(arr[-1].get("longShortRatio", 1.0))
                    top_long_pct = float(arr[-1].get("longAccount", 0.5)) * 100.0
        except Exception:
            pass

        return {
            "funding_rate_pct": funding,
            "top_ls_ratio": top_ls_ratio,
            "top_long_pct": top_long_pct,
        }

    def _okx_derivatives_fallback(self, symbol: str) -> Dict[str, Optional[float]]:
        """Respaldo global vía OKX (sin bloqueo regional en EE.UU./Vercel)."""
        base = symbol.replace("USDT", "")
        inst_id = f"{base}-USDT-SWAP"
        funding: Optional[float] = None
        top_ls_ratio: Optional[float] = None
        top_long_pct: Optional[float] = None

        try:
            r1 = self.session.get(
                f"{OKX_API}/api/v5/public/funding-rate",
                params={"instId": inst_id},
                timeout=5,
            )
            if r1.status_code == 200:
                rows = r1.json().get("data", [])
                if rows:
                    funding = float(rows[0].get("fundingRate", 0.0)) * 100.0
        except Exception:
            pass

        try:
            r2 = self.session.get(
                f"{OKX_API}/api/v5/rubik/stat/contracts/long-short-account-ratio",
                params={"ccy": base, "period": "1H"},
                timeout=5,
            )
            if r2.status_code == 200:
                rows = r2.json().get("data", [])
                if rows:
                    ratio = float(rows[0][1])
                    top_ls_ratio = ratio
                    top_long_pct = (ratio / (1.0 + ratio)) * 100.0
        except Exception:
            pass

        return {
            "funding_rate_pct": funding,
            "top_ls_ratio": top_ls_ratio,
            "top_long_pct": top_long_pct,
        }

    def get_symbol_intel(self, symbol: str) -> Dict[str, object]:
        """Devuelve Funding, Top Traders L/S, alerta de Squeeze y sesgo de ballenas (caché 2 min)."""
        sym = symbol.upper().strip()
        cache_key = f"intel:{sym}"
        cached = self._get_cached(cache_key, ttl=120.0)
        if cached is not None:
            return cached  # type: ignore[return-value]

        deriv = self._binance_derivatives(sym)
        source = "Binance Futuros"
        if deriv["funding_rate_pct"] is None and deriv["top_ls_ratio"] is None:
            deriv = self._okx_derivatives_fallback(sym)
            source = "OKX Global (Fallback)"

        funding = deriv["funding_rate_pct"]
        ls_ratio = deriv["top_ls_ratio"]
        long_pct = deriv["top_long_pct"]

        squeeze_alert = None
        whale_bias = "NEUTRAL"

        if funding is not None:
            if funding <= -0.015:
                squeeze_alert = "SHORT_SQUEEZE_RISK"
            elif funding >= 0.035:
                squeeze_alert = "LONG_SQUEEZE_RISK"

        if ls_ratio is not None:
            if ls_ratio >= 1.35:
                whale_bias = "LONG_CROWDED"
            elif ls_ratio <= 0.78:
                whale_bias = "SHORT_CROWDED"
            elif ls_ratio >= 1.10:
                whale_bias = "ALCISTA"
            elif ls_ratio <= 0.92:
                whale_bias = "BAJISTA"

        # Si hay saturación de shorts + funding negativo => alerta fuerte de Short Squeeze
        if whale_bias == "SHORT_CROWDED" and (funding is not None and funding < 0):
            squeeze_alert = "SHORT_SQUEEZE_RISK"
        elif whale_bias == "LONG_CROWDED" and (funding is not None and funding > 0.02):
            squeeze_alert = "LONG_SQUEEZE_RISK"

        out = {
            "symbol": sym,
            "intel_source": source,
            "funding_rate_pct": round(funding, 4) if funding is not None else None,
            "top_ls_ratio": round(ls_ratio, 2) if ls_ratio is not None else None,
            "top_long_pct": round(long_pct, 1) if long_pct is not None else None,
            "whale_bias": whale_bias,
            "squeeze_alert": squeeze_alert,
        }
        self._set_cached(cache_key, out)
        return out

    def get_crypto_news(self, limit: int = 12) -> list[Dict[str, object]]:
        """Obtiene noticias cripto recientes en español/inglés vía RSS público (sin API Key) y clasifica impacto."""
        cache_key = f"crypto_news:{limit}"
        cached = self._get_cached(cache_key, ttl=300.0)
        if cached is not None:
            return cached  # type: ignore[return-value]

        bullish_kw = (
            "etf inflow", "approval", "approved", "surge", "rally", "bull", "adoption",
            "buy", "accumulat", "rate cut", "partnership", "rebound", "all-time high",
            "sube", "repunte", "alcista", "compra", "adopción", "aprobación", "récord", "impulso",
        )
        bearish_kw = (
            "hack", "exploit", "sec ", "lawsuit", "crash", "plunge", "liquidat", "outflow",
            "ban", "bankrupt", "tariff", "inflation", "rate hike", "dump", "sell-off", "drop",
            "cae", "caída", "desplome", "bajista", "liquidacion", "demanda", "arancel", "inflación", "hackeo",
        )
        macro_kw = (
            "fed", "fomc", "cpi", "ipc", "inflation", "inflación", "powell",
            "treasury", "etf", "trump", "sec", "tasa", "tasas", "banco central",
        )

        items: list[Dict[str, object]] = []
        seen_titles: set[str] = set()

        for source_name, feed_url in RSS_FEEDS:
            if len(items) >= limit:
                break
            try:
                resp = self.session.get(feed_url, timeout=6)
                if resp.status_code != 200:
                    continue
                root = ET.fromstring(resp.content)
                for entry in root.findall(".//item"):
                    if len(items) >= limit:
                        break
                    title = (entry.findtext("title") or "").strip()
                    link = (entry.findtext("link") or "").strip()
                    pub_raw = (entry.findtext("pubDate") or "").strip()
                    if not title or title in seen_titles:
                        continue
                    seen_titles.add(title)

                    pub_ms = 0
                    if pub_raw:
                        try:
                            pub_ms = int(parsedate_to_datetime(pub_raw).timestamp() * 1000)
                        except Exception:
                            pub_ms = 0

                    low = title.lower()
                    b_score = sum(1 for k in bullish_kw if k in low)
                    s_score = sum(1 for k in bearish_kw if k in low)
                    is_macro = any(k in low for k in macro_kw)

                    if s_score > b_score:
                        impact = "BAJISTA"
                    elif b_score > s_score:
                        impact = "ALCISTA"
                    elif is_macro:
                        impact = "MACRO"
                    else:
                        impact = "NEUTRAL"

                    items.append(
                        {
                            "title": title,
                            "source": source_name,
                            "url": link,
                            "published_on": pub_ms,
                            "impact": impact,
                            "is_macro": is_macro,
                        }
                    )
            except Exception:
                continue

        items.sort(key=lambda x: int(x.get("published_on") or 0), reverse=True)
        result = items[:limit]
        self._set_cached(cache_key, result)
        return result
