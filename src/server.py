"""
Servidor FastAPI para el Dashboard local de Señales de Binance Futuros y Backtesting.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import time
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .backtester import run_backtest
from .binance_client import DEFAULT_PAIRS, INTERVAL_MS, BinanceClient, resample_candles
from .explosions import ExplosionMonitor
from .forecaster import forecast_live_candles
from .indicators import compute_all_indicators, detect_pro_smc, detect_sr_zones
from .journal import add_trade, delete_trade, load_trades, update_trade
from .market_intel import MarketIntelClient
from .strategy import HTF_MAP, analyze_live_symbol, get_btc_market_regime

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
IS_VERCEL = os.environ.get("VERCEL") == "1"

app = FastAPI(title="Binance Futuros Signal Lab", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def vercel_cdn_cache_middleware(request: Request, call_next):
    """En Vercel activa caché CDN Edge para reducir drásticamente invocaciones y CPU gratuito."""
    response = await call_next(request)
    if IS_VERCEL and request.method == "GET" and response.status_code == 200:
        path = request.url.path
        if path == "/api/symbols":
            response.headers["Cache-Control"] = "public, s-maxage=3600, stale-while-revalidate=7200"
        elif path == "/api/news":
            response.headers["Cache-Control"] = "public, s-maxage=180, stale-while-revalidate=300"
        elif path in ("/api/health", "/api/market-universe"):
            response.headers["Cache-Control"] = "public, s-maxage=45, stale-while-revalidate=60"
        elif path == "/api/scan-batch":
            response.headers["Cache-Control"] = "public, s-maxage=25, stale-while-revalidate=30"
    return response

client = BinanceClient()
intel_client = MarketIntelClient()
explosion_monitor = ExplosionMonitor(is_vercel=IS_VERCEL)
if not IS_VERCEL:
    explosion_monitor.start_background_watcher(client, interval_sec=25)


class AlertsConfigRequest(BaseModel):
    enabled: bool = Field(default=False)
    ntfy_topic: str = Field(default="")
    min_move_pct: float = Field(default=2.2, ge=1.0, le=15.0)
    min_vol_ratio: float = Field(default=3.0, ge=1.5, le=20.0)
    cooldown_minutes: int = Field(default=15, ge=3, le=120)


class AlertTestRequest(BaseModel):
    ntfy_topic: Optional[str] = None


class BacktestRequest(BaseModel):
    symbol: str = Field(default="BTCUSDT")
    timeframe: str = Field(default="15m")
    candles: int = Field(default=1000, ge=250, le=2000)
    min_score: int = Field(default=70, ge=40, le=95)
    risk_per_trade_pct: float = Field(default=1.0, ge=0.1, le=10.0)
    fee_pct_per_side: float = Field(default=0.04, ge=0.0, le=0.2)
    tp1_r: float = Field(default=1.0, ge=0.5, le=4.0)
    tp2_r: float = Field(default=2.0, ge=1.0, le=6.0)
    tp3_r: float = Field(default=3.2, ge=1.5, le=10.0)
    move_be_after_tp1: bool = Field(default=True)


class JournalCreateRequest(BaseModel):
    symbol: str
    direction: str
    timeframe: str = "1h"
    score: int = 0
    entry_price: float
    stop_loss: float
    tp1: float
    tp2: float
    tp3: float
    leverage: int = Field(default=5, ge=1, le=100)
    margin_usdt: float = Field(default=0.0, ge=0.0)
    notes: str = ""


class JournalUpdateRequest(BaseModel):
    status: Optional[str] = None
    exit_price: Optional[float] = None
    margin_usdt: Optional[float] = None
    notes: Optional[str] = None


@app.get("/")
@app.get("/api/index")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


def _get_cached_btc_regime() -> dict:
    try:
        b15 = client.get_klines("BTCUSDT", interval="15m", limit=10, ttl=20.0)
        b1h = client.get_klines("BTCUSDT", interval="1h", limit=120, ttl=60.0)
        b4h = client.get_klines("BTCUSDT", interval="4h", limit=120, ttl=120.0)
        reg = get_btc_market_regime(b1h, b4h)
        # Escudo de momentum inmediato 15m (evita abrir SHORT justo cuando BTC rebota fuerte o LONG cuando cae)
        btc_15m_chg = 0.0
        if len(b15) >= 4 and b15[-4].open > 0:
            btc_15m_chg = round((b15[-1].close - b15[-4].open) / b15[-4].open * 100.0, 2)
        reg["btc_15m_chg"] = btc_15m_chg
        return reg
    except Exception:
        return {"regime": "MIXED", "label_es": "Transición", "btc_price": 0.0, "allowed_alt_dir": "BOTH", "btc_15m_chg": 0.0}


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "source_mode": client.source_mode,
        "cloud_mode": IS_VERCEL,
        "fear_and_greed": intel_client.get_fear_and_greed(),
        "btc_regime": _get_cached_btc_regime(),
    }


@app.get("/api/prices")
def get_live_prices(symbols: str = Query(default="")):
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    prices = client.get_prices_map(sym_list) if sym_list else {}
    return {"source_mode": client.source_mode, "prices": prices}


@app.get("/api/news")
def get_news(limit: int = Query(default=12, ge=4, le=25)):
    news = intel_client.get_crypto_news(limit=limit)
    fng = intel_client.get_fear_and_greed()
    return {"fear_and_greed": fng, "news": news}


@app.get("/api/explosions")
def get_explosions():
    """Devuelve explosiones (Dumps/Pumps rápidos en 1-5m) SOLO cuando BTC tiene dirección clara."""
    btc_reg = _get_cached_btc_regime()
    allowed_dir = btc_reg.get("allowed_alt_dir", "BOTH")
    data = explosion_monitor.poll_once(client, notify=not IS_VERCEL, allowed_dir=allowed_dir)
    if allowed_dir not in ("LONG", "SHORT"):
        data["events"] = []
        data["paused_reason"] = "₿ BTC está en MIXTO: Explosiones en pausa automática para protegerte (usa ⭐ Mejores Señales)."
    data["cloud_mode"] = IS_VERCEL
    return data


@app.post("/api/alerts/config")
def save_alerts_config(req: AlertsConfigRequest):
    cfg = explosion_monitor.save_config(req.model_dump())
    return {"ok": True, "config": cfg, "cloud_mode": IS_VERCEL}


@app.post("/api/alerts/test")
def test_alert_push(req: AlertTestRequest):
    topic = (req.ntfy_topic or explosion_monitor.get_config().get("ntfy_topic", "")).strip()
    ok, msg = explosion_monitor.send_ntfy(
        title="Binance Signal Lab: Alerta Conectada!",
        message="Listo! Ya recibiras avisos instantaneos de caidas/subidas explosivas tipo PARTI directo en tu celular.",
        topic=topic,
        priority="high",
        tags="zap,white_check_mark",
    )
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg}


@app.get("/api/symbols")
def get_all_symbols():
    """Devuelve los 500+ pares reales de Binance Futuros USDT-M para autocompletado."""
    syms = sorted(client.get_futures_symbols_set())
    return {"count": len(syms), "symbols": syms}


@app.get("/api/pairs")
def get_pairs(limit: int = Query(default=20, ge=5, le=50)):
    try:
        pairs = client.get_top_pairs(limit=limit)
        return {"source_mode": client.source_mode, "pairs": pairs}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


def _scan_one(
    symbol: str,
    timeframe: str,
    min_score: int,
    ticker_map: dict,
    with_probs: bool = False,
) -> Optional[dict]:
    try:
        htf_tf = HTF_MAP.get(timeframe, "1h")
        candle_limit = 360 if with_probs else 250
        ltf_candles = client.get_klines(symbol, interval=timeframe, limit=candle_limit, ttl=25.0)
        htf_candles = client.get_klines(symbol, interval=htf_tf, limit=250, ttl=60.0)
        if len(ltf_candles) < 80 or len(htf_candles) < 60:
            return None
        sig = analyze_live_symbol(
            symbol=symbol,
            ltf_candles=ltf_candles,
            htf_candles=htf_candles,
            timeframe=timeframe,
            min_score=min_score,
        )
        d = sig.to_dict()
        d["current_price"] = ltf_candles[-1].close
        # Calcular antigüedad real en minutos desde la vela gatillo
        tf_mins_map = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240}
        bar_mins = tf_mins_map.get(timeframe, 60)
        trigger_close_ms = sig.timestamp + bar_mins * 60 * 1000
        age_mins = max(1, int((time.time() * 1000 - trigger_close_ms) / 60000))
        d["age_minutes"] = age_mins
        d["is_fresh"] = sig.signal_age_bars == 0 and age_mins <= bar_mins + 5
        tinfo = ticker_map.get(symbol, {})
        vol_usdt = float(tinfo.get("volume_usdt", 0.0))
        # Exigir liquidez real (>= $1.5M en 24h) para evitar monedas lentas y manipulables
        if vol_usdt > 0 and vol_usdt < 1_500_000.0:
            return None
        d["change_24h"] = tinfo.get("change_24h", 0.0)
        d["volume_usdt"] = vol_usdt

        # Calcular probabilidad histórica real de TP1 / TP2 / TP3 sobre ESTE mismo par
        if with_probs and sig.direction in ("LONG", "SHORT"):
            bt = run_backtest(
                symbol=symbol,
                ltf_candles=ltf_candles,
                htf_candles=htf_candles,
                timeframe=timeframe,
                min_score=70,
                risk_per_trade_pct=1.0,
                move_be_after_tp1=True,
            )
            s = bt.get("summary", {})
            n_tr = int(s.get("total_trades", 0))
            if n_tr >= 3:
                p_tp1 = float(s.get("tp1_rate_pct", 55.0))
                p_tp2 = float(s.get("tp2_rate_pct", 38.0))
                p_tp3 = float(s.get("tp3_rate_pct", 22.0))
                pf = float(s.get("profit_factor", 1.2))
                source_lbl = f"Histórico {symbol} ({n_tr} ops)"
            else:
                # Base estadística validada en los 8 pares principales si hay pocas ops en este par
                p_tp1, p_tp2, p_tp3, pf = (61.0, 47.0, 27.0, 2.2) if sig.score >= 90 else (56.0, 40.0, 23.0, 1.7)
                source_lbl = "Base estadística global"
            # Tiempos estimados de llegada (mediana real de esta moneda, siempre progresiva TP1 < TP2 < TP3)
            tf_defaults = {
                "5m": (1.0, 2.2, 4.0),
                "15m": (3.0, 6.0, 10.0),
                "30m": (8.0, 15.0, 22.0),
                "1h": (14.0, 24.0, 36.0),
                "4h": (24.0, 48.0, 72.0),
            }
            def_h1, def_h2, def_h3 = tf_defaults.get(timeframe, (14.0, 24.0, 36.0))
            h1 = float(s.get("avg_hours_tp1") or def_h1)
            h2 = max(float(s.get("avg_hours_tp2") or def_h2), h1 * 1.45)
            h3 = max(float(s.get("avg_hours_tp3") or def_h3), h2 * 1.45)

            def _fmt_eta(hours: float) -> str:
                if hours < 1.0:
                    return f"~{int(round(hours * 60))}m"
                if hours < 24.0:
                    return f"~{round(hours)}h"
                return f"~{round(hours / 24.0, 1)}d"

            d["probabilities"] = {
                "tp1_pct": round(p_tp1),
                "tp2_pct": round(p_tp2),
                "tp3_pct": round(p_tp3),
                "eta_tp1": _fmt_eta(float(h1)),
                "eta_tp2": _fmt_eta(float(h2)),
                "eta_tp3": _fmt_eta(float(h3)),
                "profit_factor": round(pf, 2),
                "sample_trades": n_tr,
                "source": source_lbl,
            }
        return d
    except Exception:
        return None


@app.get("/api/scan")
def scan_market(
    timeframe: str = Query(default="15m", pattern="^(5m|15m|30m|1h|4h)$"),
    min_score: int = Query(default=70, ge=40, le=95),
    limit: int = Query(default=20, ge=4, le=100),
    mode: str = Query(default="combined", pattern="^(combined|movers|volume)$"),
):
    try:
        top_pairs = client.get_top_pairs(limit=limit, mode=mode)
        symbols = [p["symbol"] for p in top_pairs] or DEFAULT_PAIRS[:limit]
        ticker_map = {p["symbol"]: p for p in top_pairs}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    results: List[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [
            pool.submit(_scan_one, sym, timeframe, min_score, ticker_map, True)
            for sym in symbols
        ]
        for fut in as_completed(futs):
            res = fut.result()
            if res is not None:
                results.append(res)

    # Ordenar: primero señales activas (LONG/SHORT) por score, luego NEUTRAL por score
    results.sort(
        key=lambda x: (1 if x["direction"] != "NEUTRAL" else 0, x["score"]),
        reverse=True,
    )
    # Filtrar Señales Activas con estándar estricto (solo EN_ZONA, PF >= 1.30, Prob TP1 >= 50% y alineadas con BTC)
    btc_regime = _get_cached_btc_regime()
    allowed_alt_dir = btc_regime.get("allowed_alt_dir", "BOTH")
    active_signals = []
    for r in results:
        if r["direction"] == "NEUTRAL":
            continue
        if r.get("signal_status") != "EN_ZONA":
            continue
        if r["symbol"] != "BTCUSDT" and allowed_alt_dir in ("LONG", "SHORT") and r["direction"] != allowed_alt_dir:
            continue
        probs = r.get("probabilities") or {}
        if probs.get("sample_trades", 0) >= 3:
            if probs.get("profit_factor", 0.0) < 1.30 or probs.get("tp1_pct", 0) < 50:
                continue
        active_signals.append(r)

    return {
        "source_mode": client.source_mode,
        "btc_regime": btc_regime,
        "timeframe": timeframe,
        "htf_timeframe": HTF_MAP.get(timeframe, "1h"),
        "min_score": min_score,
        "active_count": len(active_signals),
        "scanned_count": len(results),
        "active_signals": active_signals,
        "radar": results,
    }


def _scan_fast_tf(symbol: str, ticker_map: dict, timeframe: str = "1h") -> Optional[dict]:
    """
    Escaneo ultra-rápido por moneda soportando 5m, 15m, 30m y 1h:
    - '15m': 1 sola llamada HTTP (900 velas 15m -> construye 225 velas 1h en memoria).
    - '1h':  1 sola llamada HTTP (900 velas 1h  -> construye 225 velas 4h en memoria).
    - '5m':  500 velas 5m + 220 velas 30m.
    - '30m': 500 velas 30m + 220 velas 4h.
    """
    try:
        if timeframe == "15m":
            ltf_candles = client.get_klines(symbol, interval="15m", limit=900, ttl=15.0)
            if len(ltf_candles) < 250:
                return None
            htf_candles = resample_candles(ltf_candles, INTERVAL_MS["1h"])
            if len(htf_candles) < 205:
                return None
            tf_ms = 15 * 60 * 1000
            fresh_limit = 20
            def_h1, def_h2, def_h3 = 3.0, 6.0, 10.0
        elif timeframe == "5m":
            ltf_candles = client.get_klines(symbol, interval="5m", limit=500, ttl=10.0)
            if len(ltf_candles) < 160:
                return None
            htf_candles = client.get_klines(symbol, interval="30m", limit=220, ttl=30.0)
            if len(htf_candles) < 205:
                return None
            tf_ms = 5 * 60 * 1000
            fresh_limit = 10
            def_h1, def_h2, def_h3 = 1.0, 2.2, 4.0
        elif timeframe == "1h":
            ltf_candles = client.get_klines(symbol, interval="1h", limit=900, ttl=30.0)
            if len(ltf_candles) < 250:
                return None
            htf_candles = resample_candles(ltf_candles, INTERVAL_MS["4h"])
            if len(htf_candles) < 205:
                return None
            tf_ms = 60 * 60 * 1000
            fresh_limit = 65
            def_h1, def_h2, def_h3 = 14.0, 24.0, 36.0
        else:
            ltf_candles = client.get_klines(symbol, interval="30m", limit=500, ttl=25.0)
            if len(ltf_candles) < 160:
                return None
            htf_candles = client.get_klines(symbol, interval="4h", limit=220, ttl=60.0)
            if len(htf_candles) < 205:
                return None
            tf_ms = 30 * 60 * 1000
            fresh_limit = 35
            def_h1, def_h2, def_h3 = 8.0, 15.0, 22.0

        sig = analyze_live_symbol(
            symbol=symbol,
            ltf_candles=ltf_candles,
            htf_candles=htf_candles,
            timeframe=timeframe,
            min_score=75,
        )
        if sig.direction == "NEUTRAL" or sig.signal_status != "EN_ZONA":
            return None

        d = sig.to_dict()
        cur_p = ltf_candles[-1].close
        d["current_price"] = cur_p

        # 1. Auto-filtro estricto de riesgo: descartar SL demasiado ancho (> 2.8%)
        risk_pct = float(d.get("risk_pct", 1.5))
        if risk_pct > 2.8:
            return None

        # 2. Auto-filtro de precio vivo: descartar si ya se pegó al SL (>=60%) o si ya escapó hacia TP1 (>=45%)
        entry_ref = (sig.entry_low + sig.entry_high) / 2.0
        sl_dist = abs(entry_ref - sig.stop_loss)
        tp1_dist = abs(sig.tp1 - entry_ref)
        if sl_dist > 0 and tp1_dist > 0:
            if sig.direction == "LONG":
                adv_sl = (entry_ref - cur_p) / sl_dist
                adv_tp1 = (cur_p - entry_ref) / tp1_dist
            else:
                adv_sl = (cur_p - entry_ref) / sl_dist
                adv_tp1 = (entry_ref - cur_p) / tp1_dist
            if adv_sl >= 0.60 or adv_tp1 >= 0.45:
                return None

        trigger_close_ms = sig.timestamp + tf_ms
        age_mins = max(1, int((time.time() * 1000 - trigger_close_ms) / 60000))
        # Caducidad estricta en temporalidades rápidas: no mostrar señales viejas en 5m (>25m) ni 15m (>65m)
        max_age_by_tf = {"5m": 25, "15m": 65, "30m": 150, "1h": 360}
        if age_mins > max_age_by_tf.get(timeframe, 360):
            return None
        d["age_minutes"] = age_mins
        d["is_fresh"] = sig.signal_age_bars == 0 and age_mins <= fresh_limit
        tinfo = ticker_map.get(symbol, {})
        vol_usdt = float(tinfo.get("volume_usdt", 0.0))
        # Exigir liquidez real (>= $1.5M en 24h) para evitar monedas lentas y manipulables
        if vol_usdt > 0 and vol_usdt < 1_500_000.0:
            return None
        d["change_24h"] = tinfo.get("change_24h", 0.0)
        d["volume_usdt"] = vol_usdt

        bt = run_backtest(
            symbol=symbol,
            ltf_candles=ltf_candles,
            htf_candles=htf_candles,
            timeframe=timeframe,
            min_score=70,
            risk_per_trade_pct=1.0,
            move_be_after_tp1=True,
        )
        s = bt.get("summary", {})
        n_tr = int(s.get("total_trades", 0))
        # 3. Exigir histórico real propio de esta moneda (>= 3 ops) — fuera "Base estadística global"
        if n_tr < 3:
            return None

        p_tp1 = float(s.get("tp1_rate_pct", 55.0))
        p_tp2 = float(s.get("tp2_rate_pct", 38.0))
        p_tp3 = float(s.get("tp3_rate_pct", 22.0))
        pf = float(s.get("profit_factor", 1.2))
        source_lbl = f"Histórico {symbol} ({n_tr} ops)"

        # 4. Filtro PRO automático ("Solo las Buenas"): exigir PF >= 1.75 y Prob. TP1 >= 65%
        if pf < 1.75 or p_tp1 < 65.0:
            return None

        # Plan automático + Veredicto directo para operar sin tener que preguntar
        is_top_gem = sig.score >= 85 and pf >= 2.0 and p_tp1 >= 70.0
        verdict_label = (
            "✅ APROBADA ÉLITE · Lista para entrar (35–45% margen)"
            if is_top_gem
            else "⚡ APROBADA · Entrar con margen moderado (25–30%)"
        )
        action_plan = (
            "🎯 50% en TP1 + SL a entrada → buscar TP2"
            if p_tp2 >= 45.0
            else "🎯 Cobra 100% directo en TP1"
        )

        h1 = float(s.get("avg_hours_tp1") or def_h1)
        h2 = max(float(s.get("avg_hours_tp2") or def_h2), h1 * 1.45)
        h3 = max(float(s.get("avg_hours_tp3") or def_h3), h2 * 1.45)

        def _fmt_eta(hours: float) -> str:
            if hours < 1.0:
                return f"~{int(round(hours * 60))}m"
            if hours < 24.0:
                return f"~{round(hours)}h"
            return f"~{round(hours / 24.0, 1)}d"

        # Calcular velocidad de ganancia esperada (% ROI por hora al apalancamiento seguro)
        ev_r = (
            0.40 * (p_tp1 / 100.0) * d.get("rr_tp1", 1.0)
            + 0.35 * (p_tp2 / 100.0) * d.get("rr_tp2", 2.0)
            + 0.25 * (p_tp3 / 100.0) * d.get("rr_tp3", 3.2)
            - (1.0 - p_tp1 / 100.0) * 1.0
        )
        safe_lev = float(d.get("suggested_leverage", 5))
        risk_pct = float(d.get("risk_pct", 1.5))
        exp_roi_pct = max(0.0, ev_r * risk_pct * safe_lev)
        roi_per_hour = round(exp_roi_pct / max(h1, 0.25), 1)

        d["probabilities"] = {
            "tp1_pct": round(p_tp1),
            "tp2_pct": round(p_tp2),
            "tp3_pct": round(p_tp3),
            "eta_tp1": _fmt_eta(h1),
            "eta_tp2": _fmt_eta(h2),
            "eta_tp3": _fmt_eta(h3),
            "eta_tp1_hours": round(h1, 2),
            "roi_per_hour": roi_per_hour,
            "is_fast": h1 <= 2.5,
            "verdict_label": verdict_label,
            "action_plan": action_plan,
            "profit_factor": round(pf, 2),
            "sample_trades": n_tr,
            "source": source_lbl,
        }
        d["confirmed_timeframes"] = [timeframe]
        return d
    except Exception:
        return None


def _scan_fast_1h(symbol: str, ticker_map: dict) -> Optional[dict]:
    return _scan_fast_tf(symbol, ticker_map, timeframe="1h")


@app.get("/api/top-signals")
def get_top_signals(
    limit: int = Query(default=60, ge=10, le=100),
    mode: str = Query(default="combined", pattern="^(combined|movers|volume)$"),
):
    """
    Escaneo masivo rápido sobre el mercado completo de Binance Futuros USDT-M (50 pares en Vercel,
    hasta 80 en PC) usando 1 sola llamada HTTP por moneda (1h + 4h resampleado en memoria).
    Incluye excepción inteligente de fuerza propia para monedas descorrelacionadas (Score >= 90, PF >= 1.80).
    """
    effective_limit = min(limit, 45) if IS_VERCEL else min(limit, 80)
    universe_size = len(client.get_futures_symbols_set())
    try:
        top_pairs = client.get_top_pairs(limit=effective_limit, mode=mode)
        symbols = [p["symbol"] for p in top_pairs] or DEFAULT_PAIRS[:effective_limit]
        ticker_map = {p["symbol"]: p for p in top_pairs}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    candidates: List[dict] = []
    workers = 14 if IS_VERCEL else 10
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_scan_fast_1h, sym, ticker_map) for sym in symbols]
        for fut in as_completed(futs):
            res = fut.result()
            if res is not None:
                candidates.append(res)

    # Enriquecer con Ballenas/Funding + Filtro Director de Bitcoin (con excepción de fuerza propia 90+)
    fng = intel_client.get_fear_and_greed()
    btc_regime = _get_cached_btc_regime()
    allowed_alt_dir = btc_regime.get("allowed_alt_dir", "BOTH")
    blocked_squeeze = 0
    blocked_btc = 0
    elite: List[dict] = []
    high_quality: List[dict] = []

    if candidates:
        with ThreadPoolExecutor(max_workers=8) as pool:
            intel_futs = {
                pool.submit(intel_client.get_symbol_intel, item["symbol"]): item
                for item in candidates
            }
            for fut in as_completed(intel_futs):
                item = intel_futs[fut]
                try:
                    intel = fut.result()
                except Exception:
                    intel = None
                item["intel"] = intel

                probs = item.get("probabilities") or {}
                # 1. Filtro Director de Bitcoin (permite excepción si la moneda tiene fuerza propia 90+ y PF >= 1.80)
                if item["symbol"] != "BTCUSDT" and allowed_alt_dir in ("LONG", "SHORT"):
                    if item["direction"] != allowed_alt_dir:
                        is_decoupled_beast = (
                            item["score"] >= 90
                            and probs.get("profit_factor", 0.0) >= 1.80
                            and probs.get("tp1_pct", 0) >= 60
                        )
                        if not is_decoupled_beast:
                            blocked_btc += 1
                            continue
                        item["confirmed_timeframes"] = ["1h", "Fuerza Propia"]

                # 2. Bloquear automáticamente señales que chocan contra un Squeeze confirmado
                if intel:
                    sq = intel.get("squeeze_alert")
                    if sq == "SHORT_SQUEEZE_RISK" and item["direction"] == "SHORT":
                        blocked_squeeze += 1
                        continue
                    if sq == "LONG_SQUEEZE_RISK" and item["direction"] == "LONG":
                        blocked_squeeze += 1
                        continue

                if item["score"] >= 85:
                    item["tier"] = "ELITE"
                    elite.append(item)
                else:
                    item["tier"] = "HIGH"
                    high_quality.append(item)

    # Ordenar primero las MÁS RECIENTES para entradas al momento
    elite.sort(
        key=lambda x: (
            0 if x.get("is_fresh") else 1,
            x.get("age_minutes", 9999),
            -x["score"],
        )
    )
    high_quality.sort(
        key=lambda x: (
            0 if x.get("is_fresh") else 1,
            x.get("age_minutes", 9999),
            -x["score"],
        )
    )

    return {
        "source_mode": client.source_mode,
        "fear_and_greed": fng,
        "btc_regime": btc_regime,
        "mode": mode,
        "universe_size": universe_size,
        "scanned_pairs": len(symbols),
        "timeframes_scanned": ["1h"],
        "blocked_squeeze_count": blocked_squeeze,
        "blocked_btc_count": blocked_btc,
        "elite_count": len(elite),
        "high_quality_count": len(high_quality),
        "elite": elite,
        "high_quality": high_quality,
    }


@app.get("/api/market-universe")
def get_market_universe(
    mode: str = Query(default="combined", pattern="^(combined|movers|volume)$"),
):
    """
    Devuelve en <0.5s la lista COMPLETA de todos los pares activos de Binance Futuros USDT-M
    ordenados por prioridad, junto al régimen de BTC y Fear & Greed, para escaneo por lotes en vivo.
    """
    universe_size = len(client.get_futures_symbols_set())
    try:
        pairs = client.get_all_active_futures(mode=mode, min_volume_usdt=500_000.0)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    fng = intel_client.get_fear_and_greed()
    btc_regime = _get_cached_btc_regime()

    return {
        "source_mode": client.source_mode,
        "fear_and_greed": fng,
        "btc_regime": btc_regime,
        "mode": mode,
        "universe_size": universe_size,
        "total_active": len(pairs),
        "symbols": [p["symbol"] for p in pairs],
        "batch_size_1h": 25 if IS_VERCEL else 35,
        "batch_size_15m": 25 if IS_VERCEL else 35,
        "batch_size_30m": 14 if IS_VERCEL else 24,
        "batch_size_5m": 14 if IS_VERCEL else 24,
    }


@app.get("/api/scan-batch")
def scan_market_batch(
    symbols: str = Query(..., min_length=3),
    timeframe: str = Query(default="15m", pattern="^(5m|15m|30m|1h)$"),
):
    """
    Escanea un lote específico de símbolos (hasta 65 en local, 25 en Vercel) en pocos segundos.
    Soporta 5m, 15m, 30m y 1h para barrer el 100% del mercado de Binance Futuros.
    """
    raw_syms = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    batch_syms = raw_syms[:65]
    if not batch_syms:
        return {
            "scanned": 0,
            "blocked_btc_count": 0,
            "blocked_squeeze_count": 0,
            "elite": [],
            "high_quality": [],
        }

    # Mapa rápido de volumen/cambio 24h desde caché
    ticker_map: dict = {}
    try:
        all_p = client.get_all_active_futures(mode="combined", min_volume_usdt=500_000.0)
        ticker_map = {p["symbol"]: p for p in all_p}
    except Exception:
        pass

    candidates: List[dict] = []
    workers = 14 if IS_VERCEL else 10
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_scan_fast_tf, sym, ticker_map, timeframe) for sym in batch_syms]
        for fut in as_completed(futs):
            res = fut.result()
            if res is not None:
                candidates.append(res)

    btc_regime = _get_cached_btc_regime()
    allowed_alt_dir = btc_regime.get("allowed_alt_dir", "BOTH")
    blocked_squeeze = 0
    blocked_btc = 0
    elite: List[dict] = []
    high_quality: List[dict] = []

    if candidates:
        with ThreadPoolExecutor(max_workers=8) as pool:
            intel_futs = {
                pool.submit(intel_client.get_symbol_intel, item["symbol"]): item
                for item in candidates
            }
            for fut in as_completed(intel_futs):
                item = intel_futs[fut]
                try:
                    intel = fut.result()
                except Exception:
                    intel = None
                item["intel"] = intel

                probs = item.get("probabilities") or {}
                # 1. Filtro Director de Bitcoin (con excepción de fuerza propia 90+ y PF >= 1.80)
                if item["symbol"] != "BTCUSDT" and allowed_alt_dir in ("LONG", "SHORT"):
                    if item["direction"] != allowed_alt_dir:
                        is_decoupled_beast = (
                            item["score"] >= 90
                            and probs.get("profit_factor", 0.0) >= 1.80
                            and probs.get("tp1_pct", 0) >= 60
                        )
                        if not is_decoupled_beast:
                            blocked_btc += 1
                            continue
                        item["decoupled"] = True
                        item["confirmed_timeframes"] = [timeframe, "🚀 Fuerza Propia"]

                # 1b. Escudo de momentum inmediato de BTC (15m): no abrir SHORT si BTC rebota >=+0.55%, ni LONG si cae <=-0.55%
                btc_15m_chg = float(btc_regime.get("btc_15m_chg", 0.0))
                if item["symbol"] != "BTCUSDT":
                    if item["direction"] == "SHORT" and btc_15m_chg >= 0.55:
                        blocked_btc += 1
                        continue
                    if item["direction"] == "LONG" and btc_15m_chg <= -0.55:
                        blocked_btc += 1
                        continue

                # 2. Escudo Anti-Squeeze
                if intel:
                    sq = intel.get("squeeze_alert")
                    if sq == "SHORT_SQUEEZE_RISK" and item["direction"] == "SHORT":
                        blocked_squeeze += 1
                        continue
                    if sq == "LONG_SQUEEZE_RISK" and item["direction"] == "LONG":
                        blocked_squeeze += 1
                        continue

                if item["score"] >= 85:
                    item["tier"] = "ELITE"
                    elite.append(item)
                else:
                    item["tier"] = "HIGH"
                    high_quality.append(item)

    return {
        "source_mode": client.source_mode,
        "timeframe": timeframe,
        "scanned": len(batch_syms),
        "blocked_btc_count": blocked_btc,
        "blocked_squeeze_count": blocked_squeeze,
        "elite": elite,
        "high_quality": high_quality,
    }


@app.get("/api/signal/{symbol}")
def get_symbol_detail(
    symbol: str,
    timeframe: str = Query(default="15m", pattern="^(5m|15m|30m|1h|4h)$"),
    min_score: int = Query(default=70, ge=40, le=95),
):
    sym = symbol.upper().strip()
    htf_tf = HTF_MAP.get(timeframe, "1h")
    try:
        ltf_candles = client.get_klines(sym, interval=timeframe, limit=360, ttl=15.0)
        htf_candles = client.get_klines(sym, interval=htf_tf, limit=250, ttl=45.0)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    sig = analyze_live_symbol(
        symbol=sym,
        ltf_candles=ltf_candles,
        htf_candles=htf_candles,
        timeframe=timeframe,
        min_score=min_score,
    )
    sig_dict = sig.to_dict()
    sig_dict["current_price"] = ltf_candles[-1].close

    # Calcular probabilidades reales de TP1 / TP2 / TP3 + tiempos estimados para Resumen de Señal
    bt = run_backtest(
        symbol=sym,
        ltf_candles=ltf_candles,
        htf_candles=htf_candles,
        timeframe=timeframe,
        min_score=70,
        risk_per_trade_pct=1.0,
        move_be_after_tp1=True,
    )
    bs = bt.get("summary", {})
    n_tr = int(bs.get("total_trades", 0))
    if n_tr >= 3:
        p1, p2, p3, pf = (
            float(bs.get("tp1_rate_pct", 55.0)),
            float(bs.get("tp2_rate_pct", 38.0)),
            float(bs.get("tp3_rate_pct", 22.0)),
            float(bs.get("profit_factor", 1.2)),
        )
        src_lbl = f"Histórico {sym} ({n_tr} ops)"
    else:
        p1, p2, p3, pf = (61.0, 47.0, 27.0, 2.2) if sig.score >= 90 else (56.0, 40.0, 23.0, 1.7)
        src_lbl = "Base estadística global"

    tf_defaults = {
        "5m": (1.0, 2.2, 4.0),
        "15m": (3.0, 6.0, 10.0),
        "30m": (8.0, 15.0, 22.0),
        "1h": (14.0, 24.0, 36.0),
        "4h": (24.0, 48.0, 72.0),
    }
    def_h1, def_h2, def_h3 = tf_defaults.get(timeframe, (14.0, 24.0, 36.0))
    h1 = float(bs.get("avg_hours_tp1") or def_h1)
    h2 = max(float(bs.get("avg_hours_tp2") or def_h2), h1 * 1.45)
    h3 = max(float(bs.get("avg_hours_tp3") or def_h3), h2 * 1.45)

    def _fmt_eta(hours: float) -> str:
        if hours < 1.0:
            return f"~{int(round(hours * 60))}m"
        if hours < 24.0:
            return f"~{round(hours)}h"
        return f"~{round(hours / 24.0, 1)}d"

    sig_dict["probabilities"] = {
        "tp1_pct": round(p1),
        "tp2_pct": round(p2),
        "tp3_pct": round(p3),
        "eta_tp1": _fmt_eta(float(h1)),
        "eta_tp2": _fmt_eta(float(h2)),
        "eta_tp3": _fmt_eta(float(h3)),
        "profit_factor": round(pf, 2),
        "sample_trades": n_tr,
        "source": src_lbl,
    }

    ind = compute_all_indicators(ltf_candles)
    sym_intel = intel_client.get_symbol_intel(sym)
    funding = sym_intel.get("funding_rate_pct")
    fng = intel_client.get_fear_and_greed()
    sr_zones = detect_sr_zones(
        ind["high"], ind["low"], ltf_candles[-1].close, len(ltf_candles) - 1, lookback=110, pivot=3
    )
    pro_smc = detect_pro_smc(
        ind["open"], ind["high"], ind["low"], ind["close"], ind["atr"], tail=120
    )
    forecast = forecast_live_candles(ltf_candles, window=20, horizon=12, top_k=15)

    # Enviar las últimas 120 velas + EMA21/EMA50/VWAP para el gráfico
    tail = 120
    start = max(0, len(ltf_candles) - tail)
    chart_candles = []
    for idx in range(start, len(ltf_candles)):
        c = ltf_candles[idx].to_dict()
        e21 = ind["ema21"][idx]
        e50 = ind["ema50"][idx]
        vw = ind["vwap"][idx]
        c["ema21"] = None if e21 != e21 else round(float(e21), 8)
        c["ema50"] = None if e50 != e50 else round(float(e50), 8)
        c["vwap"] = None if vw != vw else round(float(vw), 8)
        chart_candles.append(c)

    return {
        "source_mode": client.source_mode,
        "funding_rate_pct": funding,
        "intel": sym_intel,
        "fear_and_greed": fng,
        "sr_zones": sr_zones,
        "pro_smc": pro_smc,
        "forecast": forecast,
        "signal": sig_dict,
        "candles": chart_candles,
    }


@app.post("/api/backtest")
def execute_backtest(req: BacktestRequest):
    sym = req.symbol.upper().strip()
    if req.timeframe not in HTF_MAP:
        raise HTTPException(status_code=400, detail="Temporalidad no soportada.")
    htf_tf = HTF_MAP[req.timeframe]

    # Calcular cuántas velas HTF necesitamos para cubrir el rango + 200 de warmup
    ratio_map = {"5m": 6, "15m": 4, "30m": 8, "1h": 4, "4h": 6}
    ratio = ratio_map.get(req.timeframe, 4)
    htf_limit = min(1500, (req.candles // ratio) + 220)

    try:
        ltf_candles = client.get_klines(sym, interval=req.timeframe, limit=req.candles, ttl=60.0)
        htf_candles = client.get_klines(sym, interval=htf_tf, limit=htf_limit, ttl=120.0)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    result = run_backtest(
        symbol=sym,
        ltf_candles=ltf_candles,
        htf_candles=htf_candles,
        timeframe=req.timeframe,
        min_score=req.min_score,
        risk_per_trade_pct=req.risk_per_trade_pct,
        fee_pct_per_side=req.fee_pct_per_side,
        tp1_r=req.tp1_r,
        tp2_r=req.tp2_r,
        tp3_r=req.tp3_r,
        move_be_after_tp1=req.move_be_after_tp1,
    )
    result["source_mode"] = client.source_mode
    return result


# ==================== DIARIO DE OPERACIONES (MIS ENTRADAS) ====================
@app.get("/api/journal")
def list_journal():
    trades = load_trades()
    open_syms = [t["symbol"] for t in trades if t.get("status") == "OPEN"]
    live_prices = client.get_prices_map(open_syms) if open_syms else {}

    enriched = []
    closed_wins = 0
    closed_losses = 0
    closed_be = 0
    total_pnl_usdt = 0.0
    tp1_c = tp2_c = tp3_c = 0

    for t in trades:
        item = dict(t)
        sym = item["symbol"]
        if item["status"] == "OPEN" and sym in live_prices:
            cur = live_prices[sym]
            entry = float(item["entry_price"])
            lev = int(item.get("leverage", 1))
            margin = float(item.get("margin_usdt", 0.0))
            is_long = item["direction"] == "LONG"
            raw_pct = (
                ((cur - entry) / entry) * 100.0
                if is_long
                else ((entry - cur) / entry) * 100.0
            )
            roe_pct = raw_pct * lev
            item["live_price"] = cur
            item["live_roe_pct"] = round(roe_pct, 2)
            item["live_pnl_usdt"] = round(margin * (roe_pct / 100.0), 2) if margin > 0 else 0.0

            # Detectar si el precio actual ya alcanzó algún nivel
            if is_long:
                if cur <= item["stop_loss"]:
                    item["live_alert"] = "SL_HIT"
                elif cur >= item["tp3"]:
                    item["live_alert"] = "TP3_HIT"
                elif cur >= item["tp2"]:
                    item["live_alert"] = "TP2_HIT"
                elif cur >= item["tp1"]:
                    item["live_alert"] = "TP1_HIT"
                else:
                    item["live_alert"] = None
            else:
                if cur >= item["stop_loss"]:
                    item["live_alert"] = "SL_HIT"
                elif cur <= item["tp3"]:
                    item["live_alert"] = "TP3_HIT"
                elif cur <= item["tp2"]:
                    item["live_alert"] = "TP2_HIT"
                elif cur <= item["tp1"]:
                    item["live_alert"] = "TP1_HIT"
                else:
                    item["live_alert"] = None
        else:
            item["live_price"] = None
            item["live_roe_pct"] = None
            item["live_pnl_usdt"] = None
            item["live_alert"] = None

        st = item["status"]
        if st != "OPEN":
            pnl_u = float(item.get("pnl_usdt") or 0.0)
            pnl_p = float(item.get("pnl_pct") or 0.0)
            total_pnl_usdt += pnl_u
            if st == "TP1":
                tp1_c += 1
                closed_wins += 1
            elif st == "TP2":
                tp1_c += 1
                tp2_c += 1
                closed_wins += 1
            elif st == "TP3":
                tp1_c += 1
                tp2_c += 1
                tp3_c += 1
                closed_wins += 1
            elif st == "BE":
                closed_be += 1
            elif st == "SL":
                closed_losses += 1
            else:
                if pnl_p > 0:
                    closed_wins += 1
                elif pnl_p < 0:
                    closed_losses += 1
                else:
                    closed_be += 1

        enriched.append(item)

    decided = closed_wins + closed_losses
    summary = {
        "total": len(enriched),
        "open_count": sum(1 for x in enriched if x["status"] == "OPEN"),
        "closed_count": sum(1 for x in enriched if x["status"] != "OPEN"),
        "wins": closed_wins,
        "losses": closed_losses,
        "breakeven": closed_be,
        "win_rate_pct": round((closed_wins / decided) * 100.0, 1) if decided > 0 else 0.0,
        "tp1_count": tp1_c,
        "tp2_count": tp2_c,
        "tp3_count": tp3_c,
        "total_pnl_usdt": round(total_pnl_usdt, 2),
    }
    return {"summary": summary, "trades": enriched}


@app.post("/api/journal")
def create_journal_trade(req: JournalCreateRequest):
    trade = add_trade(req.model_dump())
    return {"trade": trade}


@app.patch("/api/journal/{trade_id}")
def patch_journal_trade(trade_id: str, req: JournalUpdateRequest):
    updated = update_trade(trade_id, req.model_dump(exclude_unset=True))
    if updated is None:
        raise HTTPException(status_code=404, detail="Entrada no encontrada.")
    return {"trade": updated}


@app.delete("/api/journal/{trade_id}")
def remove_journal_trade(trade_id: str):
    if not delete_trade(trade_id):
        raise HTTPException(status_code=404, detail="Entrada no encontrada.")
    return {"deleted": True, "id": trade_id}
