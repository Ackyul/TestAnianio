"""
Motor de indicadores técnicos vectorizados con NumPy.
Incluye EMA, SMA, RSI, MACD, ATR, ADX (+DI/-DI), Bandas de Bollinger, VWAP y estructura Swing High/Low.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np

from .binance_client import Candle


def ema(values: np.ndarray, period: int) -> np.ndarray:
    """Media móvil exponencial (EMA)."""
    n = len(values)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < period or period <= 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[period - 1] = np.mean(values[:period])
    for i in range(period, n):
        out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
    return out


def sma(values: np.ndarray, period: int) -> np.ndarray:
    """Media móvil simple (SMA)."""
    n = len(values)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < period or period <= 0:
        return out
    cumsum = np.cumsum(np.insert(values, 0, 0.0))
    out[period - 1 :] = (cumsum[period:] - cumsum[:-period]) / period
    return out


def rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    """Índice de Fuerza Relativa (Wilder's RSI)."""
    n = len(closes)
    out = np.full(n, np.nan, dtype=np.float64)
    if n <= period:
        return out

    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)

    avg_gain = np.mean(gains[:period])
    avg_loss = np.mean(losses[:period])

    if avg_loss == 0:
        out[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        out[period] = 100.0 - (100.0 / (1.0 + rs))

    for i in range(period + 1, n):
        avg_gain = (avg_gain * (period - 1) + gains[i - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i - 1]) / period
        if avg_loss == 0:
            out[i] = 100.0
        else:
            rs = avg_gain / avg_loss
            out[i] = 100.0 - (100.0 / (1.0 + rs))
    return out


def macd(
    closes: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """MACD línea, señal e histograma."""
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    macd_line = ema_fast - ema_slow

    valid_idx = np.where(~np.isnan(macd_line))[0]
    signal_line = np.full(len(closes), np.nan, dtype=np.float64)
    if len(valid_idx) >= signal:
        start = valid_idx[0]
        sig_sub = ema(macd_line[start:], signal)
        signal_line[start:] = sig_sub
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def atr(
    highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int = 14
) -> np.ndarray:
    """Average True Range (Wilder)."""
    n = len(closes)
    out = np.full(n, np.nan, dtype=np.float64)
    if n <= period:
        return out

    tr = np.zeros(n, dtype=np.float64)
    tr[0] = highs[0] - lows[0]
    for i in range(1, n):
        tr[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )

    out[period] = np.mean(tr[1 : period + 1])
    for i in range(period + 1, n):
        out[i] = (out[i - 1] * (period - 1) + tr[i]) / period
    return out


def adx(
    highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int = 14
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """ADX, +DI y -DI para medir fuerza y dirección de tendencia."""
    n = len(closes)
    adx_arr = np.full(n, np.nan, dtype=np.float64)
    plus_di = np.full(n, np.nan, dtype=np.float64)
    minus_di = np.full(n, np.nan, dtype=np.float64)
    if n <= period * 2:
        return adx_arr, plus_di, minus_di

    tr = np.zeros(n, dtype=np.float64)
    plus_dm = np.zeros(n, dtype=np.float64)
    minus_dm = np.zeros(n, dtype=np.float64)

    for i in range(1, n):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]
        plus_dm[i] = up_move if (up_move > down_move and up_move > 0) else 0.0
        minus_dm[i] = down_move if (down_move > up_move and down_move > 0) else 0.0
        tr[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )

    tr_s = np.sum(tr[1 : period + 1])
    pdm_s = np.sum(plus_dm[1 : period + 1])
    mdm_s = np.sum(minus_dm[1 : period + 1])

    dx = np.full(n, np.nan, dtype=np.float64)
    for i in range(period, n):
        if i > period:
            tr_s = tr_s - (tr_s / period) + tr[i]
            pdm_s = pdm_s - (pdm_s / period) + plus_dm[i]
            mdm_s = mdm_s - (mdm_s / period) + minus_dm[i]
        if tr_s > 0:
            pdi = 100.0 * (pdm_s / tr_s)
            mdi = 100.0 * (mdm_s / tr_s)
            plus_di[i] = pdi
            minus_di[i] = mdi
            denom = pdi + mdi
            dx[i] = 100.0 * abs(pdi - mdi) / denom if denom > 0 else 0.0

    start = period * 2 - 1
    if start < n:
        adx_arr[start] = np.nanmean(dx[period : start + 1])
        for i in range(start + 1, n):
            if not np.isnan(dx[i]):
                adx_arr[i] = (adx_arr[i - 1] * (period - 1) + dx[i]) / period
    return adx_arr, plus_di, minus_di


def bollinger_bands(
    closes: np.ndarray, period: int = 20, std_mult: float = 2.0
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Bandas de Bollinger (upper, middle, lower)."""
    n = len(closes)
    mid = sma(closes, period)
    upper = np.full(n, np.nan, dtype=np.float64)
    lower = np.full(n, np.nan, dtype=np.float64)
    if n < period:
        return upper, mid, lower
    for i in range(period - 1, n):
        std = np.std(closes[i - period + 1 : i + 1])
        upper[i] = mid[i] + std_mult * std
        lower[i] = mid[i] - std_mult * std
    return upper, mid, lower


def rolling_vwap(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    volumes: np.ndarray,
    window: int = 48,
) -> np.ndarray:
    """VWAP móvil (por defecto ~12h en 15m o ~2 días en 1h)."""
    n = len(closes)
    out = np.full(n, np.nan, dtype=np.float64)
    typical = (highs + lows + closes) / 3.0
    pv = typical * volumes
    for i in range(n):
        start = max(0, i - window + 1)
        vol_sum = np.sum(volumes[start : i + 1])
        if vol_sum > 0:
            out[i] = np.sum(pv[start : i + 1]) / vol_sum
    return out


def compute_all_indicators(candles: List[Candle]) -> Dict[str, np.ndarray]:
    """Calcula todo el set de indicadores sobre una lista de velas."""
    opens = np.array([c.open for c in candles], dtype=np.float64)
    highs = np.array([c.high for c in candles], dtype=np.float64)
    lows = np.array([c.low for c in candles], dtype=np.float64)
    closes = np.array([c.close for c in candles], dtype=np.float64)
    volumes = np.array([c.volume for c in candles], dtype=np.float64)

    macd_line, macd_sig, macd_hist = macd(closes)
    adx_val, plus_di, minus_di = adx(highs, lows, closes, 14)
    bb_up, bb_mid, bb_low = bollinger_bands(closes, 20, 2.0)
    vol_sma = sma(volumes, 20)
    vol_ratio = np.where(vol_sma > 0, volumes / vol_sma, 1.0)

    return {
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
        "ema9": ema(closes, 9),
        "ema21": ema(closes, 21),
        "ema50": ema(closes, 50),
        "ema200": ema(closes, 200),
        "rsi": rsi(closes, 14),
        "macd": macd_line,
        "macd_signal": macd_sig,
        "macd_hist": macd_hist,
        "atr": atr(highs, lows, closes, 14),
        "adx": adx_val,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "bb_upper": bb_up,
        "bb_mid": bb_mid,
        "bb_lower": bb_low,
        "vwap": rolling_vwap(highs, lows, closes, volumes, window=48),
        "vol_ratio": vol_ratio,
    }


def detect_rsi_divergence(
    lows: np.ndarray, highs: np.ndarray, rsi_arr: np.ndarray, i: int, lookback: int = 24
) -> str:
    """
    Detecta divergencia clásica de RSI mirando las últimas `lookback` velas (sin lookahead):
    - 'BULLISH': precio hace mínimo igual/más bajo pero RSI hace mínimo claramente más alto (aviso de rebote).
    - 'BEARISH': precio hace máximo igual/más alto pero RSI hace máximo claramente más bajo (aviso de caída).
    - 'NONE': sin divergencia clara.
    """
    if i < lookback + 5 or np.isnan(rsi_arr[i]):
        return "NONE"

    # Ventana previa (barras [i - lookback : i - 5]) vs ventana reciente ([i - 4 : i + 1])
    prev_slice = slice(i - lookback, i - 5)
    rec_slice = slice(i - 4, i + 1)

    prev_lows = lows[prev_slice]
    rec_lows = lows[rec_slice]
    prev_rsi = rsi_arr[prev_slice]
    rec_rsi = rsi_arr[rec_slice]

    if not np.isnan(prev_rsi).all() and not np.isnan(rec_rsi).all():
        p_min_idx = int(np.argmin(prev_lows))
        r_min_idx = int(np.argmin(rec_lows))
        p_low = prev_lows[p_min_idx]
        r_low = rec_lows[r_min_idx]
        p_rsi_l = prev_rsi[p_min_idx]
        r_rsi_l = rec_rsi[r_min_idx]
        if (
            not np.isnan(p_rsi_l)
            and not np.isnan(r_rsi_l)
            and r_low <= p_low * 1.003
            and r_rsi_l >= p_rsi_l + 4.5
            and p_rsi_l <= 42.0
        ):
            return "BULLISH"

        prev_highs = highs[prev_slice]
        rec_highs = highs[rec_slice]
        p_max_idx = int(np.argmax(prev_highs))
        r_max_idx = int(np.argmax(rec_highs))
        p_high = prev_highs[p_max_idx]
        r_high = rec_highs[r_max_idx]
        p_rsi_h = prev_rsi[p_max_idx]
        r_rsi_h = rec_rsi[r_max_idx]
        if (
            not np.isnan(p_rsi_h)
            and not np.isnan(r_rsi_h)
            and r_high >= p_high * 0.997
            and r_rsi_h <= p_rsi_h - 4.5
            and p_rsi_h >= 58.0
        ):
            return "BEARISH"

    return "NONE"


def detect_sr_zones(
    highs: np.ndarray,
    lows: np.ndarray,
    price: float,
    i: int,
    lookback: int = 80,
    pivot: int = 3,
) -> Dict[str, List[float]]:
    """
    Detecta los Techos (resistencias / puntos altos anteriores) y Pisos (soportes / puntos bajos anteriores)
    agrupando pivotes cercanos (tolerancia 0.7%) para obtener niveles limpios sin ruido.
    """
    if i < pivot * 2 + 5:
        return {"resistances": [], "supports": []}

    start = max(pivot, i - lookback)
    end = i - pivot
    raw_res: List[float] = []
    raw_sup: List[float] = []

    for k in range(start, end):
        h_win = highs[k - pivot : k + pivot + 1]
        l_win = lows[k - pivot : k + pivot + 1]
        if highs[k] == np.max(h_win):
            raw_res.append(float(highs[k]))
        if lows[k] == np.min(l_win):
            raw_sup.append(float(lows[k]))

    def _cluster(levels: List[float], tol_pct: float = 0.007) -> List[float]:
        if not levels:
            return []
        levels_sorted = sorted(levels)
        clusters: List[List[float]] = [[levels_sorted[0]]]
        for lv in levels_sorted[1:]:
            if abs(lv - clusters[-1][-1]) / max(clusters[-1][-1], 1e-9) <= tol_pct:
                clusters[-1].append(lv)
            else:
                clusters.append([lv])
        # Ordenar por cantidad de toques (más fuerte primero) y promediar cada zona
        clusters.sort(key=len, reverse=True)
        return [sum(cl) / len(cl) for cl in clusters]

    all_res = _cluster(raw_res)
    all_sup = _cluster(raw_sup)

    # Resistencias arriba del precio actual (máx 3 más cercanas) y Soportes abajo (máx 3 más cercanos)
    res_above = sorted([r for r in all_res if r >= price * 0.998], key=lambda x: x - price)[:3]
    sup_below = sorted([s for s in all_sup if s <= price * 1.002], key=lambda x: price - x)[:3]
    return {"resistances": res_above, "supports": sup_below}



def detect_pro_smc(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr_arr: np.ndarray,
    tail: int = 120,
) -> Dict[str, object]:
    """
    Detecta estructuras profesionales Smart Money Concepts (SMC) + Fibonacci Golden Pocket
    sobre la ventana visible del gráfico (`tail` velas):
    - Fair Value Gaps (FVG) sin mitigar (máx 2 alcistas + 2 bajistas más recientes)
    - Order Blocks (OB) institucionales (1 alcista + 1 bajista más relevantes)
    - Zona Dorada de Fibonacci (0.50, 0.618, 0.65) del impulso dominante
    """
    n = len(closes)
    start = max(0, n - tail)
    o = opens[start:]
    h = highs[start:]
    l = lows[start:]
    c = closes[start:]
    a = atr_arr[start:]
    m = len(c)
    if m < 25:
        return {"fvgs": [], "order_blocks": [], "fib": None, "notes": []}

    cur_price = float(c[-1])

    # 1. Fair Value Gaps (FVG) de 3 velas que aún no han sido rellenados por completo
    fvgs = []
    for k in range(2, m - 1):
        atr_k = float(a[k]) if not np.isnan(a[k]) else (float(h[k] - l[k]) or 1e-6)
        if l[k] > h[k - 2] and (l[k] - h[k - 2]) >= atr_k * 0.25:
            gap_low = float(h[k - 2])
            gap_high = float(l[k])
            mitigated = bool(np.min(l[k + 1 :]) <= gap_low) if k + 1 < m else False
            if not mitigated:
                fvgs.append({"type": "BULLISH", "idx": k - 1, "low": gap_low, "high": gap_high})
        if h[k] < l[k - 2] and (l[k - 2] - h[k]) >= atr_k * 0.25:
            gap_low = float(h[k])
            gap_high = float(l[k - 2])
            mitigated = bool(np.max(h[k + 1 :]) >= gap_high) if k + 1 < m else False
            if not mitigated:
                fvgs.append({"type": "BEARISH", "idx": k - 1, "low": gap_low, "high": gap_high})

    bull_fvgs = [x for x in fvgs if x["type"] == "BULLISH"][-2:]
    bear_fvgs = [x for x in fvgs if x["type"] == "BEARISH"][-2:]
    selected_fvgs = bull_fvgs + bear_fvgs

    # 2. Order Blocks (última vela contraria antes de un impulso fuerte > 1.4 ATR)
    bull_obs = []
    bear_obs = []
    for k in range(2, m - 3):
        atr_k = float(a[k]) if not np.isnan(a[k]) else 0.0
        if atr_k <= 0:
            continue
        if c[k] < o[k] and (float(np.max(c[k + 1 : k + 3])) - float(h[k])) >= atr_k * 1.4:
            if float(l[k]) < cur_price:
                bull_obs.append({"type": "BULLISH", "idx": k, "low": float(l[k]), "high": float(o[k])})
        if c[k] > o[k] and (float(l[k]) - float(np.min(c[k + 1 : k + 3]))) >= atr_k * 1.4:
            if float(h[k]) > cur_price:
                bear_obs.append({"type": "BEARISH", "idx": k, "low": float(o[k]), "high": float(h[k])})

    selected_obs = []
    if bull_obs:
        selected_obs.append(bull_obs[-1])
    if bear_obs:
        selected_obs.append(bear_obs[-1])

    # 3. Fibonacci Golden Pocket (0.50, 0.618, 0.65) del swing dominante en últimas 80 velas
    win = min(80, m)
    h_sub = h[-win:]
    l_sub = l[-win:]
    hi_idx = int(np.argmax(h_sub))
    lo_idx = int(np.argmin(l_sub))
    swing_hi = float(h_sub[hi_idx])
    swing_lo = float(l_sub[lo_idx])
    span = swing_hi - swing_lo
    fib = None
    if span > 0:
        if hi_idx < lo_idx:
            fib = {
                "trend": "BEARISH",
                "high": swing_hi,
                "low": swing_lo,
                "f50": swing_lo + span * 0.50,
                "f618": swing_lo + span * 0.618,
                "f65": swing_lo + span * 0.65,
            }
        else:
            fib = {
                "trend": "BULLISH",
                "high": swing_hi,
                "low": swing_lo,
                "f50": swing_hi - span * 0.50,
                "f618": swing_hi - span * 0.618,
                "f65": swing_hi - span * 0.65,
            }

    notes = []
    if fib:
        gp_lo = min(fib["f618"], fib["f65"])
        gp_hi = max(fib["f618"], fib["f65"])
        if gp_lo * 0.995 <= cur_price <= gp_hi * 1.005:
            notes.append(f"Precio en Zona Dorada Fibonacci 0.618–0.65 ({gp_lo:.5g} – {gp_hi:.5g})")
        else:
            notes.append(f"Zona Dorada Fib 0.618: {fib['f618']:.5g}")
    if selected_obs:
        for ob in selected_obs:
            lbl = "OB Alcista (soporte)" if ob["type"] == "BULLISH" else "OB Bajista (resistencia)"
            notes.append(f"{lbl}: {ob['low']:.5g} – {ob['high']:.5g}")
    if selected_fvgs:
        notes.append(f"{len(selected_fvgs)} hueco(s) FVG sin rellenar visibles en el gráfico")

    return {
        "fvgs": selected_fvgs,
        "order_blocks": selected_obs,
        "fib": fib,
        "notes": notes,
    }
