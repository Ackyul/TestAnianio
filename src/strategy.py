"""
Motor de señales intradía multi-temporalidad (LONG y SHORT) con gestión de riesgo por ATR,
puntuación de confluencias (0-100) y objetivos escalonados TP1, TP2 y TP3.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np

from .binance_client import Candle
from .indicators import compute_all_indicators, detect_rsi_divergence, detect_sr_zones

HTF_MAP = {
    "5m": "30m",
    "15m": "1h",
    "30m": "4h",
    "1h": "4h",
    "4h": "1d",
}


def price_decimals(price: float) -> int:
    if price >= 1000:
        return 2
    if price >= 10:
        return 3
    if price >= 1:
        return 4
    if price >= 0.01:
        return 5
    if price >= 0.0001:
        return 6
    return 8


def fmt_price(price: float) -> float:
    return round(float(price), price_decimals(price))


@dataclass
class SignalResult:
    symbol: str
    timeframe: str
    htf_timeframe: str
    direction: str  # "LONG", "SHORT", "NEUTRAL"
    score: int
    timestamp: int
    price: float
    entry_low: float
    entry_high: float
    stop_loss: float
    tp1: float
    tp2: float
    tp3: float
    risk_pct: float
    rr_tp1: float
    rr_tp2: float
    rr_tp3: float
    suggested_leverage: int
    confluences: List[str] = field(default_factory=list)
    metrics: Dict[str, float] = field(default_factory=dict)
    htf_trend: str = "NEUTRAL"
    signal_status: str = "EN_ZONA"  # EN_ZONA, ALEJADA, TP1_ALCANZADO, INVALIDADA_SL
    signal_age_bars: int = 0
    probabilities: Dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "htf_timeframe": self.htf_timeframe,
            "direction": self.direction,
            "score": self.score,
            "timestamp": self.timestamp,
            "price": self.price,
            "entry_low": self.entry_low,
            "entry_high": self.entry_high,
            "stop_loss": self.stop_loss,
            "tp1": self.tp1,
            "tp2": self.tp2,
            "tp3": self.tp3,
            "risk_pct": round(self.risk_pct, 2),
            "rr_tp1": round(self.rr_tp1, 2),
            "rr_tp2": round(self.rr_tp2, 2),
            "rr_tp3": round(self.rr_tp3, 2),
            "suggested_leverage": self.suggested_leverage,
            "max_safe_leverage": max(2, min(50, int(55.0 / max(self.risk_pct, 0.5)))),
            "confluences": self.confluences,
            "metrics": self.metrics,
            "htf_trend": self.htf_trend,
            "signal_status": self.signal_status,
            "signal_age_bars": self.signal_age_bars,
            "probabilities": self.probabilities,
        }


def get_btc_market_regime(
    btc_1h_candles: List[Candle], btc_4h_candles: List[Candle]
) -> Dict[str, object]:
    """
    Determina el régimen director de Bitcoin (1h + 4h) para filtrar altcoins:
    - 'BULLISH': 1h y 4h alcistas -> priorizar solo LONGs en altcoins.
    - 'BEARISH': 1h y 4h bajistas -> priorizar solo SHORTs en altcoins.
    - 'MIXED': 1h y 4h en desacuerdo (transición/rebote) -> cautela.
    """
    if len(btc_1h_candles) < 60 or len(btc_4h_candles) < 60:
        return {"regime": "MIXED", "label_es": "Transición", "btc_price": 0.0, "allowed_alt_dir": "BOTH"}

    ind_1h = compute_all_indicators(btc_1h_candles)
    ind_4h = compute_all_indicators(btc_4h_candles)
    i1 = len(btc_1h_candles) - 2
    i4 = len(btc_4h_candles) - 2

    c1, e21_1, e50_1 = float(ind_1h["close"][i1]), float(ind_1h["ema21"][i1]), float(ind_1h["ema50"][i1])
    c4, e21_4, e50_4 = float(ind_4h["close"][i4]), float(ind_4h["ema21"][i4]), float(ind_4h["ema50"][i4])
    live_price = float(btc_1h_candles[-1].close)

    if any(np.isnan(x) for x in (e21_1, e50_1, e21_4, e50_4)):
        return {"regime": "MIXED", "label_es": "Transición", "btc_price": fmt_price(live_price), "allowed_alt_dir": "BOTH"}

    bull_1h = c1 > e50_1 and c1 > e21_1
    bear_1h = c1 < e50_1 and c1 < e21_1
    bull_4h = c4 > e50_4 and e21_4 >= e50_4
    bear_4h = c4 < e50_4 and e21_4 <= e50_4

    if bull_1h and bull_4h:
        return {
            "regime": "BULLISH",
            "label_es": "ALCISTA (Solo LONGs)",
            "btc_price": fmt_price(live_price),
            "allowed_alt_dir": "LONG",
        }
    if bear_1h and bear_4h:
        return {
            "regime": "BEARISH",
            "label_es": "BAJISTA (Solo SHORTs)",
            "btc_price": fmt_price(live_price),
            "allowed_alt_dir": "SHORT",
        }
    return {
        "regime": "MIXED",
        "label_es": "MIXTO (Cautela)",
        "btc_price": fmt_price(live_price),
        "allowed_alt_dir": "BOTH",
    }


def get_htf_bias(htf_ind: Dict[str, np.ndarray], idx: int) -> tuple[str, bool]:
    """Determina la tendencia macro en el índice cerrado más reciente de HTF."""
    if idx < 50:
        return "NEUTRAL", False
    c = htf_ind["close"][idx]
    e21 = htf_ind["ema21"][idx]
    e50 = htf_ind["ema50"][idx]
    e200 = htf_ind["ema200"][idx]
    if np.isnan(e21) or np.isnan(e50):
        return "NEUTRAL", False

    macro_aligned = False
    if c > e50 and e21 > e50:
        macro_aligned = (not np.isnan(e200)) and (c > e200)
        return "BULLISH", macro_aligned
    if c < e50 and e21 < e50:
        macro_aligned = (not np.isnan(e200)) and (c < e200)
        return "BEARISH", macro_aligned
    return "NEUTRAL", False


def evaluate_bar(
    symbol: str,
    timeframe: str,
    htf_timeframe: str,
    ltf_candles: List[Candle],
    ltf_ind: Dict[str, np.ndarray],
    i: int,
    htf_trend: str,
    htf_macro_aligned: bool,
    tp1_r: float = 1.0,
    tp2_r: float = 2.0,
    tp3_r: float = 3.2,
    min_score: int = 70,
) -> SignalResult:
    """
    Evalúa una vela específica (índice `i`) usando solo información disponible hasta `i`.
    Utilizada tanto por el escáner en vivo como por el backtester histórico.
    """
    c = float(ltf_ind["close"][i])
    o = float(ltf_ind["open"][i])
    h = float(ltf_ind["high"][i])
    l = float(ltf_ind["low"][i])
    e9 = float(ltf_ind["ema9"][i])
    e21 = float(ltf_ind["ema21"][i])
    e50 = float(ltf_ind["ema50"][i])
    rsi_v = float(ltf_ind["rsi"][i])
    rsi_prev = float(ltf_ind["rsi"][i - 1]) if i > 0 else rsi_v
    mh = float(ltf_ind["macd_hist"][i])
    mh_prev = float(ltf_ind["macd_hist"][i - 1]) if i > 0 else mh
    atr_v = float(ltf_ind["atr"][i])
    adx_v = float(ltf_ind["adx"][i])
    pdi = float(ltf_ind["plus_di"][i])
    mdi = float(ltf_ind["minus_di"][i])
    vwap_v = float(ltf_ind["vwap"][i])
    vol_r = float(ltf_ind["vol_ratio"][i])
    bb_up = float(ltf_ind["bb_upper"][i])
    bb_low = float(ltf_ind["bb_lower"][i])

    ts = ltf_candles[i].open_time

    # Validar que los indicadores clave estén listos y evitar activos sin volatilidad (stablecoins)
    if any(np.isnan(x) for x in (e9, e21, e50, rsi_v, mh, atr_v, adx_v, vwap_v)):
        return _neutral_signal(symbol, timeframe, htf_timeframe, ts, c, htf_trend)
    if c <= 0 or (atr_v / c) < 0.0025:
        return _neutral_signal(symbol, timeframe, htf_timeframe, ts, c, htf_trend)

    # Filtro anti-sobreextensión (evita comprar techos o shortear suelos tras caídas/subidas verticales)
    dist_ema50_atr = (c - e50) / atr_v if atr_v > 0 else 0.0
    long_overextended = (dist_ema50_atr > 2.6) or (
        not np.isnan(bb_up) and c > bb_up and rsi_v > 66
    )
    short_overextended = (dist_ema50_atr < -2.6) or (
        not np.isnan(bb_low) and c < bb_low and rsi_v < 34
    )

    long_score = 0
    short_score = 0
    long_reasons: List[str] = []
    short_reasons: List[str] = []

    # 1. Tendencia Mayor (HTF + EMA200 macro) — hasta 30 pts
    if htf_trend == "BULLISH":
        pts = 30 if htf_macro_aligned else 10
        long_score += pts
        if htf_macro_aligned:
            long_reasons.append(f"Tendencia {htf_timeframe} alcista fuerte (sobre EMA50 y EMA200)")
        else:
            long_reasons.append(f"Tendencia {htf_timeframe} alcista (aún bajo EMA200)")
    elif htf_trend == "BEARISH":
        pts = 30 if htf_macro_aligned else 10
        short_score += pts
        if htf_macro_aligned:
            short_reasons.append(f"Tendencia {htf_timeframe} bajista fuerte (bajo EMA50 y EMA200)")
        else:
            short_reasons.append(f"Tendencia {htf_timeframe} bajista (aún sobre EMA200)")

    # 2. Alineación de EMAs en temporalidad operativa — hasta 15 pts
    if e9 > e21 > e50 and c > e21:
        long_score += 15
        long_reasons.append("EMAs 9 > 21 > 50 alineadas al alza")
    elif e21 > e50 and c > e21:
        long_score += 10
        long_reasons.append("Precio sobre EMA21 con sesgo alcista")

    if e9 < e21 < e50 and c < e21:
        short_score += 15
        short_reasons.append("EMAs 9 < 21 < 50 alineadas a la baja")
    elif e21 < e50 and c < e21:
        short_score += 10
        short_reasons.append("Precio bajo EMA21 con sesgo bajista")

    # 3. Fuerza de Tendencia (ADX + DI) — hasta 15 pts (tendencias fuertes ADX >= 32 pagan más)
    if adx_v >= 20 and pdi > mdi:
        long_score += 15 if adx_v >= 32 else 10
        long_reasons.append(f"Fuerza alcista confirmada (ADX {adx_v:.1f}, +DI > -DI)")
    elif adx_v >= 20 and mdi > pdi:
        short_score += 15 if adx_v >= 32 else 10
        short_reasons.append(f"Fuerza bajista confirmada (ADX {adx_v:.1f}, -DI > +DI)")

    # 4. Gatillo de Pullback / Rechazo o Ruptura — hasta 20 pts
    recent_lows = ltf_ind["low"][max(0, i - 3) : i + 1]
    recent_highs = ltf_ind["high"][max(0, i - 3) : i + 1]
    prev_10_high = float(np.max(ltf_ind["high"][max(0, i - 10) : i])) if i >= 10 else h
    prev_10_low = float(np.min(ltf_ind["low"][max(0, i - 10) : i])) if i >= 10 else l

    # Pullback alcista hacia EMA21 o VWAP con vela de cierre alcista
    touched_support = (
        np.min(recent_lows) <= e21 * 1.004 or np.min(recent_lows) <= vwap_v * 1.004
    )
    bullish_candle = c > o and (c - l) > (h - c) * 0.8
    if touched_support and bullish_candle and c > e9:
        long_score += 20
        long_reasons.append("Rebote alcista en zona EMA21/VWAP con vela de rechazo")
    elif c > prev_10_high and bullish_candle:
        long_score += 16
        long_reasons.append("Ruptura alcista de máximo de últimas 10 velas")

    # Pullback bajista hacia EMA21 o VWAP con vela de cierre bajista
    touched_resistance = (
        np.max(recent_highs) >= e21 * 0.996 or np.max(recent_highs) >= vwap_v * 0.996
    )
    bearish_candle = c < o and (h - c) > (c - l) * 0.8
    if touched_resistance and bearish_candle and c < e9:
        short_score += 20
        short_reasons.append("Rechazo bajista en zona EMA21/VWAP")
    elif c < prev_10_low and bearish_candle:
        short_score += 16
        short_reasons.append("Ruptura bajista de mínimo de últimas 10 velas")

    # 5. Momentum (RSI en zona sana + MACD girando) — hasta 15 pts
    if 46 <= rsi_v <= 68 and rsi_v >= rsi_prev - 1.0:
        long_score += 8
        if mh > mh_prev:
            long_score += 7
            long_reasons.append(f"Momentum alcista sano (RSI {rsi_v:.1f} + MACD creciente)")
        else:
            long_reasons.append(f"RSI en zona de impulso ({rsi_v:.1f})")

    if 32 <= rsi_v <= 54 and rsi_v <= rsi_prev + 1.0:
        short_score += 8
        if mh < mh_prev:
            short_score += 7
            short_reasons.append(f"Momentum bajista sano (RSI {rsi_v:.1f} + MACD decreciente)")
        else:
            short_reasons.append(f"RSI en zona de caída ({rsi_v:.1f})")

    # 6. Confirmación de VWAP y Volumen limpio (evita picos ruidosos de clímax) — hasta 10 pts
    if c >= vwap_v and vol_r <= 1.10:
        long_score += 10
        long_reasons.append(f"Pullback limpio sobre VWAP (vol controlado {vol_r:.2f}x)")
    elif c >= vwap_v:
        long_score += 5
        long_reasons.append("Precio cotizando sobre VWAP")

    if c <= vwap_v and vol_r <= 1.10:
        short_score += 10
        short_reasons.append(f"Pullback limpio bajo VWAP (vol controlado {vol_r:.2f}x)")
    elif c <= vwap_v:
        short_score += 5
        short_reasons.append("Precio cotizando bajo VWAP")

    # 7. Penalización anti-clímax y persecución de precio (evita falsos 90-100 en velas agotadas)
    candle_range = h - l
    candle_body = abs(c - o)
    is_climax_candle = atr_v > 0 and (candle_range > 2.0 * atr_v or candle_body > 1.4 * atr_v)
    dist_ema21_atr = abs(c - e21) / atr_v if atr_v > 0 else 0.0

    if is_climax_candle:
        long_score = max(0, long_score - 15)
        short_score = max(0, short_score - 15)
    if dist_ema21_atr > 1.4:
        long_score = max(0, long_score - 10)
        short_score = max(0, short_score - 10)

    rsi_div = detect_rsi_divergence(
        ltf_ind["low"], ltf_ind["high"], ltf_ind["rsi"], i, lookback=24
    )
    sr = detect_sr_zones(ltf_ind["high"], ltf_ind["low"], c, i, lookback=70, pivot=3)
    near_resistance = any(0 <= (r - c) <= atr_v * 0.70 for r in sr["resistances"])
    near_support = any(0 <= (c - s) <= atr_v * 0.70 for s in sr["supports"])

    metrics = {
        "rsi": round(rsi_v, 1),
        "adx": round(adx_v, 1),
        "atr_pct": round((atr_v / c) * 100.0, 2) if c > 0 else 0.0,
        "vol_ratio": round(vol_r, 2),
        "ema21": fmt_price(e21),
        "ema50": fmt_price(e50),
        "vwap": fmt_price(vwap_v),
        "rsi_divergence": rsi_div,
    }

    # Determinar dirección ganadora (HTF alineada + sin sobreextensión + sin divergencia + sin chocar contra piso/techo)
    can_long = (
        (htf_trend == "BULLISH")
        and (not long_overextended)
        and (rsi_div != "BEARISH")
        and (not near_resistance)
    )
    can_short = (
        (htf_trend == "BEARISH")
        and (not short_overextended)
        and (rsi_div != "BULLISH")
        and (not near_support)
    )

    if can_long and long_score >= short_score and long_score >= min_score:
        direction = "LONG"
        score = min(100, long_score)
        reasons = long_reasons
    elif can_short and short_score > long_score and short_score >= min_score:
        direction = "SHORT"
        score = min(100, short_score)
        reasons = short_reasons
    else:
        best_score = max(long_score, short_score)
        best_reasons = list(long_reasons if long_score >= short_score else short_reasons)
        if htf_trend == "NEUTRAL" and best_score >= min_score:
            best_reasons.append(f"Filtrado: tendencia {htf_timeframe} lateral (NEUTRAL)")
        elif long_score >= min_score and near_resistance:
            best_reasons.append("Filtrado: chocando justo contra un techo/resistencia anterior")
        elif short_score >= min_score and near_support:
            best_reasons.append("Filtrado: chocando justo contra un piso/soporte anterior")
        elif long_score >= min_score and rsi_div == "BEARISH":
            best_reasons.append("Filtrado: divergencia bajista de RSI (riesgo de techo)")
        elif short_score >= min_score and rsi_div == "BULLISH":
            best_reasons.append("Filtrado: divergencia alcista de RSI (riesgo de rebote)")
        elif long_score >= min_score and long_overextended:
            best_reasons.append(f"Filtrado: precio sobreextendido sobre EMA50 ({dist_ema50_atr:+.1f} ATR)")
        elif short_score >= min_score and short_overextended:
            best_reasons.append(f"Filtrado: precio sobreextendido bajo EMA50 ({dist_ema50_atr:+.1f} ATR)")
        res = _neutral_signal(symbol, timeframe, htf_timeframe, ts, c, htf_trend)
        res.score = best_score
        res.confluences = best_reasons
        res.metrics = metrics
        return res

    # Cálculo de SL por estructura + ATR (con límites de seguridad)
    swing_lookback = max(0, i - 8)
    atr_dist = atr_v * 1.65

    if direction == "LONG":
        swing_low = float(np.min(ltf_ind["low"][swing_lookback : i + 1]))
        raw_sl = min(swing_low - atr_v * 0.25, c - atr_dist)
        dist = c - raw_sl
        dist = max(c * 0.0055, min(dist, c * 0.035))
        sl = c - dist
        entry_low = c - atr_v * 0.20
        entry_high = c + atr_v * 0.10
        tp1 = c + dist * tp1_r
        tp2 = c + dist * tp2_r
        tp3 = c + dist * tp3_r
    else:
        swing_high = float(np.max(ltf_ind["high"][swing_lookback : i + 1]))
        raw_sl = max(swing_high + atr_v * 0.25, c + atr_dist)
        dist = raw_sl - c
        dist = max(c * 0.0055, min(dist, c * 0.035))
        sl = c + dist
        entry_low = c - atr_v * 0.10
        entry_high = c + atr_v * 0.20
        tp1 = c - dist * tp1_r
        tp2 = c - dist * tp2_r
        tp3 = c - dist * tp3_r

    risk_pct = (dist / c) * 100.0
    # Apalancamiento sugerido prudente (evita liquidación antes del SL con margen cómodo)
    suggested_lev = max(2, min(10, int(15.0 / max(risk_pct, 0.5))))

    return SignalResult(
        symbol=symbol,
        timeframe=timeframe,
        htf_timeframe=htf_timeframe,
        direction=direction,
        score=score,
        timestamp=ts,
        price=fmt_price(c),
        entry_low=fmt_price(entry_low),
        entry_high=fmt_price(entry_high),
        stop_loss=fmt_price(sl),
        tp1=fmt_price(tp1),
        tp2=fmt_price(tp2),
        tp3=fmt_price(tp3),
        risk_pct=risk_pct,
        rr_tp1=tp1_r,
        rr_tp2=tp2_r,
        rr_tp3=tp3_r,
        suggested_leverage=suggested_lev,
        confluences=reasons,
        metrics=metrics,
        htf_trend=htf_trend,
    )


def _neutral_signal(
    symbol: str,
    timeframe: str,
    htf_timeframe: str,
    timestamp: int,
    price: float,
    htf_trend: str,
) -> SignalResult:
    p = fmt_price(price)
    return SignalResult(
        symbol=symbol,
        timeframe=timeframe,
        htf_timeframe=htf_timeframe,
        direction="NEUTRAL",
        score=0,
        timestamp=timestamp,
        price=p,
        entry_low=p,
        entry_high=p,
        stop_loss=p,
        tp1=p,
        tp2=p,
        tp3=p,
        risk_pct=0.0,
        rr_tp1=0.0,
        rr_tp2=0.0,
        rr_tp3=0.0,
        suggested_leverage=1,
        confluences=[],
        metrics={},
        htf_trend=htf_trend,
    )


def analyze_live_symbol(
    symbol: str,
    ltf_candles: List[Candle],
    htf_candles: List[Candle],
    timeframe: str = "15m",
    min_score: int = 70,
) -> SignalResult:
    """
    Busca la señal activa más reciente en las últimas 10 velas cerradas y CONGELA sus niveles
    (Entrada, SL, TP1, TP2, TP3) para que no cambien en cada vela:
    - Si esa señal ya tocó SL en velas posteriores -> se descarta (evita señales muertas).
    - Si ya tocó TP1 -> se marca como TP1_ALCANZADO (evita entrar tarde).
    - Si sigue viva dentro/cerca de la zona -> mantiene los niveles originales fijos.
    """
    htf_tf = HTF_MAP.get(timeframe, "1h")
    ltf_ind = compute_all_indicators(ltf_candles)
    htf_ind = compute_all_indicators(htf_candles)

    last_closed = len(ltf_candles) - 2 if len(ltf_candles) >= 2 else len(ltf_candles) - 1
    current_price = ltf_candles[-1].close
    lookback = min(10, max(1, last_closed - 60))
    start_bar = max(60, last_closed - lookback)

    # Buscar el primer gatillo válido dentro de la ventana reciente (orden cronológico)
    htf_ptr = 0
    htf_len = len(htf_candles)
    active_sig: Optional[SignalResult] = None
    active_bar_idx: int = last_closed

    for i in range(start_bar, last_closed + 1):
        while htf_ptr + 1 < htf_len and htf_candles[htf_ptr + 1].close_time <= ltf_candles[i].open_time:
            htf_ptr += 1

        if active_sig is not None:
            # Verificar si la señal congelada tocó SL o TP1 en la vela `i`
            b = ltf_candles[i]
            if active_sig.direction == "LONG":
                if b.low <= active_sig.stop_loss:
                    active_sig = None  # Tocó SL -> descartada
                    continue
                if b.high >= active_sig.tp1:
                    active_sig.signal_status = "TP1_ALCANZADO"
            else:
                if b.high >= active_sig.stop_loss:
                    active_sig = None  # Tocó SL -> descartada
                    continue
                if b.low <= active_sig.tp1:
                    active_sig.signal_status = "TP1_ALCANZADO"
            continue

        htf_t, htf_m = get_htf_bias(htf_ind, htf_ptr)
        cand = evaluate_bar(
            symbol=symbol,
            timeframe=timeframe,
            htf_timeframe=htf_tf,
            ltf_candles=ltf_candles,
            ltf_ind=ltf_ind,
            i=i,
            htf_trend=htf_t,
            htf_macro_aligned=htf_m,
            min_score=min_score,
        )
        if cand.direction in ("LONG", "SHORT"):
            active_sig = cand
            active_bar_idx = i

    if active_sig is not None:
        # Verificar también la vela viva actual (-1)
        live_bar = ltf_candles[-1]
        if active_sig.direction == "LONG":
            if live_bar.low <= active_sig.stop_loss:
                active_sig = None
            elif live_bar.high >= active_sig.tp1:
                active_sig.signal_status = "TP1_ALCANZADO"
        else:
            if live_bar.high >= active_sig.stop_loss:
                active_sig = None
            elif live_bar.low <= active_sig.tp1:
                active_sig.signal_status = "TP1_ALCANZADO"

    if active_sig is not None:
        active_sig.signal_age_bars = max(0, last_closed - active_bar_idx)
        # Comprobar si el precio actual sigue realmente cerca de la zona de entrada (máx 40% hacia TP1)
        if active_sig.signal_status != "TP1_ALCANZADO":
            r_dist = abs(active_sig.price - active_sig.stop_loss)
            move_toward_tp = (
                (current_price - active_sig.price)
                if active_sig.direction == "LONG"
                else (active_sig.price - current_price)
            )
            if r_dist > 0 and move_toward_tp > r_dist * 0.40:
                active_sig.signal_status = "ALEJADA"
            else:
                active_sig.signal_status = "EN_ZONA"
        return active_sig

    # Si no hay señal viva, devolver el estado actual de la última vela cerrada para el radar
    htf_idx = len(htf_candles) - 2 if len(htf_candles) >= 2 else len(htf_candles) - 1
    htf_trend, htf_macro = get_htf_bias(htf_ind, htf_idx)
    latest = evaluate_bar(
        symbol=symbol,
        timeframe=timeframe,
        htf_timeframe=htf_tf,
        ltf_candles=ltf_candles,
        ltf_ind=ltf_ind,
        i=last_closed,
        htf_trend=htf_trend,
        htf_macro_aligned=htf_macro,
        min_score=min_score,
    )
    if latest.direction != "NEUTRAL":
        # Si justo la última vela disparó pero la vela viva ya tocó SL, marcar NEUTRAL
        latest.direction = "NEUTRAL"
        latest.signal_status = "INVALIDADA_SL"
    return latest
