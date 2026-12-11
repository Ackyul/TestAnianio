"""
Cliente de datos de mercado para Binance Futuros USDT-M.
No requiere API Key (usa endpoints públicos de mercado).
Incluye caché en memoria y respaldo automático a Binance Vision si el endpoint de futuros está restringido por región.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import requests

from .futures_symbols import ALL_BINANCE_FUTURES_SYMBOLS

FUTURES_BASE_URLS = [
    "https://fapi.binance.com",
    "https://fapi1.binance.com",
    "https://fapi2.binance.com",
]
SPOT_FALLBACK_URL = "https://data-api.binance.vision"
MEXC_CONTRACT_URL = "https://contract.mexc.com"

MEXC_INTERVAL_MAP = {
    "5m": "Min5",
    "15m": "Min15",
    "30m": "Min30",
    "1h": "Min60",
    "4h": "Hour4",
    "1d": "Day1",
}

# Lista verificada de pares reales de Binance Futuros USDT-M (cripto de alta liquidez)
VERIFIED_FUTURES_PAIRS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT",
    "AVAXUSDT", "LINKUSDT", "SUIUSDT", "ADAUSDT", "NEARUSDT", "APTUSDT",
    "ARBUSDT", "OPUSDT", "WIFUSDT", "PEPEUSDT", "LTCUSDT", "DOTUSDT",
    "TRXUSDT", "UNIUSDT", "AAVEUSDT", "ATOMUSDT", "FILUSDT", "ETCUSDT",
    "INJUSDT", "FETUSDT", "RENDERUSDT", "TAOUSDT", "TONUSDT", "ENAUSDT",
    "PENDLEUSDT", "WLDUSDT", "SEIUSDT", "TIAUSDT", "JUPUSDT", "ONDOUSDT",
    "BCHUSDT", "HBARUSDT", "XLMUSDT", "ALGOUSDT", "ICPUSDT", "STXUSDT",
    "GALAUSDT", "SANDUSDT", "MANAUSDT", "CRVUSDT", "LDOUSDT", "MKRUSDT",
    "SHIBUSDT", "BONKUSDT", "FLOKIUSDT", "HYPEUSDT", "TRUMPUSDT", "VIRTUALUSDT",
]

DEFAULT_PAIRS = VERIFIED_FUTURES_PAIRS[:16]

# Stablecoins, activos envueltos y perpetuos TradFi que NUNCA deben analizarse
EXCLUDED_PREFIXES = (
    "USDC", "FDUSD", "TUSD", "USDP", "BUSD", "EUR", "AEUR", "USTC",
    "USD1", "RLUSD", "USDE", "PYUSD", "DAI", "USDD", "XUSD", "BFUSD",
    "EURI", "PAXG", "WBTC", "WBETH", "BNSOL", "STETH", "USDS", "GUSD",
    "NVDA", "AAPL", "TSLA", "MSFT", "AMZN", "META", "GOOG", "MU",
    "AMD", "INTC", "SOXL", "SOXS", "SPY", "QQQ", "COIN", "MSTR",
    "SNDK", "PLTR", "NFLX", "BABA", "GME", "HOOD", "ORCL", "AVGO",
    "XAG", "XAU",
)

# Mapeo de temporalidad a milisegundos
INTERVAL_MS = {
    "5m": 5 * 60 * 1000,
    "15m": 15 * 60 * 1000,
    "30m": 30 * 60 * 1000,
    "1h": 60 * 60 * 1000,
    "4h": 4 * 60 * 60 * 1000,
    "1d": 24 * 60 * 60 * 1000,
}


@dataclass
class Candle:
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time: int

    def to_dict(self) -> dict:
        return {
            "time": self.open_time // 1000,
            "open_time": self.open_time,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
        }


def resample_candles(candles: List[Candle], target_interval_ms: int) -> List[Candle]:
    """Agrupa velas (ej. 1h -> 4h) en memoria con cero llamadas HTTP extra."""
    if not candles:
        return []
    buckets: Dict[int, List[Candle]] = {}
    for c in candles:
        bucket_start = (c.open_time // target_interval_ms) * target_interval_ms
        buckets.setdefault(bucket_start, []).append(c)

    out: List[Candle] = []
    for b_start in sorted(buckets.keys()):
        grp = buckets[b_start]
        out.append(
            Candle(
                open_time=b_start,
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=sum(x.volume for x in grp),
                close_time=b_start + target_interval_ms - 1,
            )
        )
    return out


class BinanceClient:
    def __init__(self, timeout: int = 12):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "BinanceSignalLab/1.0",
                "Accept": "application/json",
            }
        )
        self.timeout = timeout
        self._cache: Dict[str, Tuple[float, object]] = {}
        self.source_mode: str = "futures"  # "futures" o "spot-fallback"

    def _get_cached(self, key: str, ttl: float) -> Optional[object]:
        entry = self._cache.get(key)
        if entry and (time.time() - entry[0]) < ttl:
            return entry[1]
        return None

    def _set_cached(self, key: str, value: object) -> None:
        self._cache[key] = (time.time(), value)

    def _request_json(
        self,
        futures_path: str,
        spot_path: str,
        params: dict,
        prefer_vision: bool = True,
    ) -> object:
        last_err: Optional[Exception] = None

        # Para descargas masivas de velas, usar primero data-api.binance.vision (CDN público separado)
        # para NO consumir jamás el límite de IP de fapi.binance.com donde el usuario opera en Binance.
        if prefer_vision:
            try:
                resp = self.session.get(
                    f"{SPOT_FALLBACK_URL}{spot_path}", params=params, timeout=self.timeout
                )
                if resp.status_code == 200:
                    self.source_mode = "futures"
                    return resp.json()
            except Exception as exc:
                last_err = exc

        for base in FUTURES_BASE_URLS:
            try:
                resp = self.session.get(
                    f"{base}{futures_path}", params=params, timeout=self.timeout
                )
                if resp.status_code == 200:
                    self.source_mode = "futures"
                    return resp.json()
                # Si es 451 (geo-restricción) o 429/418 (rate-limit), NO reintentar otros fapi
                if resp.status_code in (451, 429, 418):
                    last_err = RuntimeError(f"HTTP {resp.status_code} en {base}")
                    break
                last_err = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
            except Exception as exc:
                last_err = exc

        if not prefer_vision:
            # Fallback a Binance Vision (datos públicos globales sin bloqueo regional)
            try:
                resp = self.session.get(
                    f"{SPOT_FALLBACK_URL}{spot_path}", params=params, timeout=self.timeout
                )
                if resp.status_code == 200:
                    self.source_mode = "spot-fallback"
                    return resp.json()
                raise RuntimeError(
                    f"Fallback HTTP {resp.status_code}: {resp.text[:200]}"
                )
            except Exception as exc:
                raise RuntimeError(
                    f"No se pudo conectar a Binance ({last_err} | fallback: {exc})"
                ) from exc

        raise RuntimeError(f"No se pudo conectar a Binance ({last_err})")

    def _get_mexc_klines(self, symbol: str, interval: str, limit: int) -> List[Candle]:
        """Respaldo global vía MEXC Futuros para monedas solo-Futuros (FIGHT, JCT, PIEVERSE, HYPE, etc.)."""
        base = symbol.upper().replace("USDT", "")
        mexc_iv = MEXC_INTERVAL_MAP.get(interval, "Min60")
        iv_ms = INTERVAL_MS.get(interval, 60 * 60 * 1000)
        resp = self.session.get(
            f"{MEXC_CONTRACT_URL}/api/v1/contract/kline/{base}_USDT",
            params={"interval": mexc_iv},
            timeout=self.timeout,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"MEXC HTTP {resp.status_code}")
        payload = resp.json().get("data") or {}
        times = payload.get("time") or []
        opens = payload.get("open") or []
        highs = payload.get("high") or []
        lows = payload.get("low") or []
        closes = payload.get("close") or []
        vols = payload.get("vol") or []
        n = min(len(times), len(opens), len(highs), len(lows), len(closes), len(vols))
        if n == 0:
            raise RuntimeError(f"Símbolo {symbol} sin datos en MEXC Futuros")

        candles: List[Candle] = []
        start = max(0, n - limit)
        for idx in range(start, n):
            ot = int(times[idx]) * 1000
            candles.append(
                Candle(
                    open_time=ot,
                    open=float(opens[idx]),
                    high=float(highs[idx]),
                    low=float(lows[idx]),
                    close=float(closes[idx]),
                    volume=float(vols[idx]),
                    close_time=ot + iv_ms - 1,
                )
            )
        candles.sort(key=lambda c: c.open_time)
        self.source_mode = "futures-global"
        return candles

    def get_klines(
        self, symbol: str, interval: str = "15m", limit: int = 300, ttl: float = 20.0
    ) -> List[Candle]:
        """Obtiene velas OHLCV (Binance Futuros -> Binance Spot -> MEXC Futuros global)."""
        symbol = symbol.upper().strip()
        cache_key = f"klines:{symbol}:{interval}:{limit}"
        cached = self._get_cached(cache_key, ttl)
        if cached is not None:
            return cached  # type: ignore[return-value]

        all_rows: list = []
        remaining = limit
        end_time: Optional[int] = None

        try:
            while remaining > 0:
                batch = min(remaining, 1000)
                params: dict = {"symbol": symbol, "interval": interval, "limit": batch}
                if end_time is not None:
                    params["endTime"] = end_time

                rows = self._request_json(
                    "/fapi/v1/klines", "/api/v3/klines", params=params, prefer_vision=True
                )
                if not isinstance(rows, list) or not rows:
                    break

                all_rows = rows + all_rows
                remaining -= len(rows)
                if len(rows) < batch:
                    break
                end_time = int(rows[0][0]) - 1
        except Exception:
            # Si falló Binance (ej. moneda solo-Futuros desde Vercel EE.UU.), usar MEXC Futuros global
            candles = self._get_mexc_klines(symbol, interval, limit)
            self._set_cached(cache_key, candles)
            return candles

        # Eliminar duplicados preservando orden cronológico
        seen = set()
        candles = []
        for r in all_rows:
            ot = int(r[0])
            if ot in seen:
                continue
            seen.add(ot)
            candles.append(
                Candle(
                    open_time=ot,
                    open=float(r[1]),
                    high=float(r[2]),
                    low=float(r[3]),
                    close=float(r[4]),
                    volume=float(r[5]),
                    close_time=int(r[6]),
                )
            )
        candles.sort(key=lambda c: c.open_time)
        self._set_cached(cache_key, candles)
        return candles

    def get_futures_symbols_set(self) -> set[str]:
        """Obtiene el conjunto exacto de símbolos activos en Binance Futuros USDT-M."""
        cached = self._get_cached("futures_symbols_set", ttl=3600.0)
        if cached is not None:
            return cached  # type: ignore[return-value]

        for base in FUTURES_BASE_URLS:
            try:
                resp = self.session.get(f"{base}/fapi/v1/exchangeInfo", timeout=6)
                if resp.status_code == 200:
                    syms = {
                        str(s.get("symbol", ""))
                        for s in resp.json().get("symbols", [])
                        if s.get("contractType") == "PERPETUAL"
                        and s.get("status") == "TRADING"
                        and str(s.get("quoteAsset", "")) == "USDT"
                    }
                    if syms:
                        self._set_cached("futures_symbols_set", syms)
                        return syms
            except Exception:
                pass

        # En Vercel/EE.UU. donde fapi está bloqueado, usamos el catálogo oficial completo (500+ pares Futuros USDT-M)
        fallback_set = set(ALL_BINANCE_FUTURES_SYMBOLS)
        self._set_cached("futures_symbols_set", fallback_set)
        return fallback_set

    def get_top_pairs(self, limit: int = 20, mode: str = "combined") -> List[dict]:
        """
        Pre-escanea TODOS los pares reales de Binance Futuros USDT-M (500+) en 1 llamada y devuelve:
        - 'volume': Top por liquidez 24h.
        - 'movers': Altcoins explosivas del día (movimiento sano 3% a 40% y buen volumen).
        - 'combined': Mitad Top Volumen + mitad Altcoins Explosivas (lo mejor de ambos mundos).
        """
        cache_key = f"top_pairs:{limit}:{mode}"
        cached = self._get_cached(cache_key, ttl=120.0)
        if cached is not None:
            return cached  # type: ignore[return-value]

        valid_futures = self.get_futures_symbols_set()
        data = self._request_json("/fapi/v1/ticker/24hr", "/api/v3/ticker/24hr", {})
        if not isinstance(data, list):
            return [{"symbol": s, "price": 0.0, "change_24h": 0.0, "volume_usdt": 0.0} for s in DEFAULT_PAIRS[:limit]]

        usdt_pairs = []
        for item in data:
            sym = str(item.get("symbol", ""))
            if not sym.endswith("USDT") or "_" in sym:
                continue
            if sym not in valid_futures:
                continue
            if any(sym.startswith(p) for p in EXCLUDED_PREFIXES):
                continue
            try:
                qv = float(item.get("quoteVolume", 0.0))
                price = float(item.get("lastPrice", 0.0))
                chg = float(item.get("priceChangePercent", 0.0))
            except (TypeError, ValueError):
                continue
            if qv < 1_000_000 or price <= 0:
                continue
            if 0.985 <= price <= 1.015 and abs(chg) < 0.4:
                continue
            usdt_pairs.append(
                {
                    "symbol": sym,
                    "price": price,
                    "change_24h": round(chg, 2),
                    "volume_usdt": round(qv, 2),
                }
            )

        by_vol = sorted(usdt_pairs, key=lambda x: x["volume_usdt"], reverse=True)

        # Altcoins con impulso real hoy (3% a 45%, desde $1M de volumen 24h como PARTI, ALLO, etc.)
        movers_pool = [
            x for x in usdt_pairs
            if 3.0 <= abs(x["change_24h"]) <= 45.0 and x["volume_usdt"] >= 1_000_000
        ]
        by_movers = sorted(
            movers_pool,
            key=lambda x: abs(x["change_24h"]) * math.log10(max(x["volume_usdt"], 10.0)),
            reverse=True,
        )

        if mode == "volume":
            result = by_vol[:limit]
        elif mode == "movers":
            result = by_movers[:limit] if len(by_movers) >= limit else (by_movers + [x for x in by_vol if x not in by_movers])[:limit]
        else:
            # combined: 40% Top Volumen + 60% Altcoins Explosivas sin duplicados
            vol_quota = max(4, int(limit * 0.4))
            selected: List[dict] = []
            seen: set[str] = set()
            for item in by_vol[:vol_quota]:
                selected.append(item)
                seen.add(item["symbol"])
            for item in by_movers:
                if len(selected) >= limit:
                    break
                if item["symbol"] not in seen:
                    selected.append(item)
                    seen.add(item["symbol"])
            for item in by_vol:
                if len(selected) >= limit:
                    break
                if item["symbol"] not in seen:
                    selected.append(item)
                    seen.add(item["symbol"])
            result = selected[:limit]

        self._set_cached(cache_key, result)
        return result

    def get_all_active_futures(
        self, mode: str = "combined", min_volume_usdt: float = 500_000.0
    ) -> List[dict]:
        """
        Devuelve TODOS los pares activos de Binance Futuros USDT-M (sin truncar),
        ordenados para que las monedas de mayor liquidez e impulso salgan en los primeros lotes.
        """
        cache_key = f"all_active_futures:{mode}:{int(min_volume_usdt)}"
        cached = self._get_cached(cache_key, ttl=120.0)
        if cached is not None:
            return cached  # type: ignore[return-value]

        valid_futures = self.get_futures_symbols_set()
        data = self._request_json("/fapi/v1/ticker/24hr", "/api/v3/ticker/24hr", {})
        if not isinstance(data, list):
            return [
                {"symbol": s, "price": 0.0, "change_24h": 0.0, "volume_usdt": 0.0}
                for s in DEFAULT_PAIRS
            ]

        usdt_pairs: List[dict] = []
        for item in data:
            sym = str(item.get("symbol", ""))
            if not sym.endswith("USDT") or "_" in sym:
                continue
            if sym not in valid_futures:
                continue
            if any(sym.startswith(p) for p in EXCLUDED_PREFIXES):
                continue
            try:
                qv = float(item.get("quoteVolume", 0.0))
                price = float(item.get("lastPrice", 0.0))
                chg = float(item.get("priceChangePercent", 0.0))
            except (TypeError, ValueError):
                continue
            if qv < min_volume_usdt or price <= 0:
                continue
            if 0.985 <= price <= 1.015 and abs(chg) < 0.4:
                continue
            usdt_pairs.append(
                {
                    "symbol": sym,
                    "price": price,
                    "change_24h": round(chg, 2),
                    "volume_usdt": round(qv, 2),
                }
            )

        by_vol = sorted(usdt_pairs, key=lambda x: x["volume_usdt"], reverse=True)
        by_movers = sorted(
            usdt_pairs,
            key=lambda x: abs(x["change_24h"]) * math.log10(max(x["volume_usdt"], 10.0)),
            reverse=True,
        )

        if mode == "volume":
            result = by_vol
        elif mode == "movers":
            result = by_movers
        else:
            # combined: primeros 25 top volumen + primeros 35 más explosivos + el resto del mercado por actividad
            selected: List[dict] = []
            seen: set[str] = set()
            for item in by_vol[:25]:
                selected.append(item)
                seen.add(item["symbol"])
            for item in by_movers[:45]:
                if item["symbol"] not in seen:
                    selected.append(item)
                    seen.add(item["symbol"])
            for item in by_movers:
                if item["symbol"] not in seen:
                    selected.append(item)
                    seen.add(item["symbol"])
            result = selected

        self._set_cached(cache_key, result)
        return result

    def get_prices_map(self, symbols: List[str]) -> Dict[str, float]:
        """Obtiene precios actuales de mercado para una lista de símbolos en una sola llamada."""
        if not symbols:
            return {}
        wanted = {s.upper().strip() for s in symbols}
        cache_key = "all_ticker_prices"
        cached = self._get_cached(cache_key, ttl=8.0)
        if cached is None:
            try:
                data = self._request_json(
                    "/fapi/v1/ticker/price", "/api/v3/ticker/price", {}, prefer_vision=False
                )
                price_map = {}
                if isinstance(data, list):
                    for row in data:
                        sym = str(row.get("symbol", ""))
                        try:
                            price_map[sym] = float(row.get("price", 0.0))
                        except (TypeError, ValueError):
                            pass
                self._set_cached(cache_key, price_map)
                cached = price_map
            except Exception:
                return {}
        return {sym: cached[sym] for sym in wanted if sym in cached}  # type: ignore[index]

    def get_funding_rate(self, symbol: str) -> Optional[float]:
        """Obtiene el funding rate actual en Futuros USDT-M (si está disponible)."""
        if self.source_mode != "futures":
            return None
        cache_key = f"funding:{symbol}"
        cached = self._get_cached(cache_key, ttl=60.0)
        if cached is not None:
            return cached  # type: ignore[return-value]
        try:
            resp = self.session.get(
                f"{FUTURES_BASE_URLS[0]}/fapi/v1/premiumIndex",
                params={"symbol": symbol.upper()},
                timeout=6,
            )
            if resp.status_code == 200:
                val = float(resp.json().get("lastFundingRate", 0.0)) * 100.0
                self._set_cached(cache_key, val)
                return val
        except Exception:
            pass
        return None
