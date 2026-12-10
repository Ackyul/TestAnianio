"""
Algoritmo dedicado exclusivamente a proyectar la trayectoria futura de la gráfica
mediante búsqueda de patrones históricos similares (K-Nearest Neighbors sobre series normalizadas)
+ consenso direccional y banda de confianza (percentiles 25-75).

Diseñado en NumPy puro (cero dependencias pesadas, compatible con Vercel) y sin lookahead bias.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np

from .binance_client import Candle
from .indicators import compute_all_indicators


def forecast_at_index(
    closes: np.ndarray,
    ema21: np.ndarray,
    rsi_arr: np.ndarray,
    atr_arr: np.ndarray,
    i: int,
    window: int = 20,
    horizon: int = 12,
    top_k: int = 15,
) -> Optional[Dict[str, object]]:
    """
    Pronostica las próximas `horizon` velas a partir del índice `i` usando ÚNICAMENTE
    patrones históricos cerrados antes de `i - horizon` (cero fuga de datos futuros).
    """
    if i < window + horizon + 40:
        return None
    cur_c = float(closes[i])
    cur_atr = float(atr_arr[i])
    if cur_c <= 0 or np.isnan(cur_atr) or cur_atr <= 0 or np.isnan(ema21[i]) or np.isnan(rsi_arr[i]):
        return None

    # Vector actual: retornos normalizados por ATR de las últimas `window` velas + estado RSI/EMA21
    cur_slice = closes[i - window : i + 1]
    cur_rets = np.diff(cur_slice) / cur_atr
    cur_norm = np.linalg.norm(cur_rets)
    if cur_norm < 1e-6:
        return None
    cur_vec = cur_rets / cur_norm
    cur_ema_dist = (cur_c - float(ema21[i])) / cur_atr
    cur_rsi_z = (float(rsi_arr[i]) - 50.0) / 25.0

    # Buscar los top_k patrones más parecidos en el pasado (dejando margen de `horizon` velas)
    max_cand = i - horizon - 1
    min_cand = max(window + 25, i - 900)
    if max_cand <= min_cand + top_k:
        return None

    scored = []
    # Paso de 2 velas para evitar seleccionar patrones casi idénticos consecutivos
    for j in range(min_cand, max_cand, 2):
        atr_j = float(atr_arr[j])
        if np.isnan(atr_j) or atr_j <= 0 or np.isnan(ema21[j]) or np.isnan(rsi_arr[j]):
            continue
        sub = closes[j - window : j + 1]
        rets = np.diff(sub) / atr_j
        rn = np.linalg.norm(rets)
        if rn < 1e-6:
            continue
        vec = rets / rn
        # Similitud coseno de la forma de velas + cercanía de contexto (EMA21 y RSI)
        shape_sim = float(np.dot(cur_vec, vec))
        ema_diff = abs(((float(closes[j]) - float(ema21[j])) / atr_j) - cur_ema_dist)
        rsi_diff = abs(((float(rsi_arr[j]) - 50.0) / 25.0) - cur_rsi_z)
        total_sim = shape_sim - 0.12 * ema_diff - 0.10 * rsi_diff
        scored.append((total_sim, j, atr_j))

    if len(scored) < top_k:
        return None

    scored.sort(key=lambda x: x[0], reverse=True)
    best = scored[:top_k]

    # Construir trayectorias futuras normalizadas en múltiplos de ATR y re-escalar al ATR actual
    future_paths = []
    weights = []
    for sim, j, atr_j in best:
        base_j = float(closes[j])
        fut_c = closes[j + 1 : j + 1 + horizon]
        if len(fut_c) < horizon:
            continue
        # Cambio en unidades de ATR respecto al cierre de j, aplicado al precio/ATR actual
        delta_atr = (fut_c - base_j) / atr_j
        projected_prices = cur_c + delta_atr * cur_atr
        future_paths.append(projected_prices)
        weights.append(max(0.05, sim + 1.0))

    if len(future_paths) < 5:
        return None

    paths_arr = np.array(future_paths, dtype=np.float64)  # (K, horizon)
    w_arr = np.array(weights, dtype=np.float64)
    w_arr = w_arr / np.sum(w_arr)

    mean_path = np.sum(paths_arr * w_arr[:, None], axis=0)
    p25_path = np.percentile(paths_arr, 25, axis=0)
    p75_path = np.percentile(paths_arr, 75, axis=0)

    # Consenso direccional en el horizonte final (y a mitad del horizonte)
    end_deltas = paths_arr[:, -1] - cur_c
    up_count = int(np.sum(end_deltas > 0))
    down_count = int(np.sum(end_deltas < 0))
    total_k = len(paths_arr)

    expected_move_pct = ((float(mean_path[-1]) - cur_c) / cur_c) * 100.0
    if expected_move_pct >= 0:
        direction = "UP"
        consensus_pct = round((up_count / total_k) * 100.0, 1)
    else:
        direction = "DOWN"
        consensus_pct = round((down_count / total_k) * 100.0, 1)

    return {
        "current_price": cur_c,
        "direction": direction,
        "consensus_pct": consensus_pct,
        "expected_move_pct": round(expected_move_pct, 2),
        "analogs_used": total_k,
        "mean_path": [float(x) for x in mean_path],
        "p25_path": [float(x) for x in p25_path],
        "p75_path": [float(x) for x in p75_path],
    }


def forecast_live_candles(
    candles: List[Candle], window: int = 20, horizon: int = 12, top_k: int = 15
) -> Optional[Dict[str, object]]:
    """Ejecuta el pronosticador sobre la última vela cerrada de una moneda."""
    if len(candles) < 120:
        return None
    ind = compute_all_indicators(candles)
    idx = len(candles) - 1
    return forecast_at_index(
        ind["close"], ind["ema21"], ind["rsi"], ind["atr"], idx,
        window=window, horizon=horizon, top_k=top_k,
    )
