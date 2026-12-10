"""
Backtester histórico vela a vela sin lookahead bias.
Simula gestión profesional de salidas parciales:
- 40% en TP1 (y mueve SL a Breakeven + comisiones)
- 35% en TP2 (y mueve SL a TP1 para proteger ganancias)
- 25% en TP3
Incluye comisiones reales de Binance Futuros (taker 0.04% por lado = 0.08% ida y vuelta).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np

from .binance_client import Candle
from .indicators import compute_all_indicators
from .strategy import HTF_MAP, evaluate_bar, fmt_price, get_htf_bias


@dataclass
class BacktestTrade:
    id: int
    symbol: str
    direction: str
    score: int
    entry_time: int
    exit_time: int
    entry_price: float
    stop_loss: float
    tp1: float
    tp2: float
    tp3: float
    hit_tp1: bool
    hit_tp2: bool
    hit_tp3: bool
    outcome: str  # "TP3", "TP2+Trail", "TP1+BE", "SL", "OPEN_CLOSE"
    pnl_r: float
    pnl_account_pct: float
    hours_to_tp1: Optional[float] = None
    hours_to_tp2: Optional[float] = None
    hours_to_tp3: Optional[float] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "direction": self.direction,
            "score": self.score,
            "entry_time": self.entry_time,
            "exit_time": self.exit_time,
            "entry_price": self.entry_price,
            "stop_loss": self.stop_loss,
            "tp1": self.tp1,
            "tp2": self.tp2,
            "tp3": self.tp3,
            "hit_tp1": self.hit_tp1,
            "hit_tp2": self.hit_tp2,
            "hit_tp3": self.hit_tp3,
            "outcome": self.outcome,
            "pnl_r": round(self.pnl_r, 2),
            "pnl_account_pct": round(self.pnl_account_pct, 2),
        }


def run_backtest(
    symbol: str,
    ltf_candles: List[Candle],
    htf_candles: List[Candle],
    timeframe: str = "15m",
    min_score: int = 70,
    risk_per_trade_pct: float = 1.0,
    fee_pct_per_side: float = 0.04,
    tp1_r: float = 1.0,
    tp2_r: float = 2.0,
    tp3_r: float = 3.2,
    move_be_after_tp1: bool = True,
) -> Dict[str, object]:
    """Ejecuta un backtest histórico completo y retorna métricas + curva de capital + operaciones."""
    htf_tf = HTF_MAP.get(timeframe, "1h")
    ltf_ind = compute_all_indicators(ltf_candles)
    htf_ind = compute_all_indicators(htf_candles)

    # Pesos de cierre parcial (suman 1.0)
    w1, w2, w3 = 0.40, 0.35, 0.25

    trades: List[BacktestTrade] = []
    equity = 100.0
    peak_equity = 100.0
    max_drawdown_pct = 0.0
    equity_curve = []

    n = len(ltf_candles)
    htf_ptr = 0
    htf_len = len(htf_candles)

    active: Optional[dict] = None
    cooldown_until = 0
    trade_id = 0

    start_idx = 60  # Margen para estabilizar EMA50/ADX/ATR
    if n <= start_idx + 10:
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "error": "No hay suficientes velas históricas para ejecutar el backtest.",
            "summary": {},
            "equity_curve": [],
            "trades": [],
        }

    equity_curve.append({"time": ltf_candles[start_idx].open_time // 1000, "equity": 100.0})

    for i in range(start_idx, n):
        bar = ltf_candles[i]

        # Avanzar puntero HTF solo a velas YA CERRADAS (cero lookahead bias)
        while htf_ptr + 1 < htf_len and htf_candles[htf_ptr + 1].close_time <= bar.open_time:
            htf_ptr += 1

        # 1. Gestionar operación activa en la vela actual
        if active is not None:
            direction = active["direction"]
            entry = active["entry"]
            r_dist = active["r_dist"]
            sl = active["sl"]
            tp1 = active["tp1"]
            tp2 = active["tp2"]
            tp3 = active["tp3"]

            closed_now = False
            if direction == "LONG":
                # Conservador: si SL y TP se tocan en la misma vela, asumimos SL primero
                if bar.low <= sl:
                    rem = active["remaining"]
                    exit_r = (sl - entry) / r_dist
                    active["realized_r"] += rem * exit_r
                    active["remaining"] = 0.0
                    closed_now = True
                else:
                    if not active["hit_tp1"] and bar.high >= tp1:
                        active["hit_tp1"] = True
                        active["hours_to_tp1"] = max(0.25, (bar.open_time - active["entry_time"]) / 3_600_000.0)
                        active["realized_r"] += w1 * tp1_r
                        active["remaining"] -= w1
                        if move_be_after_tp1:
                            active["sl"] = entry
                    if not active["hit_tp2"] and bar.high >= tp2:
                        active["hit_tp2"] = True
                        active["hours_to_tp2"] = max(0.25, (bar.open_time - active["entry_time"]) / 3_600_000.0)
                        active["realized_r"] += w2 * tp2_r
                        active["remaining"] -= w2
                        if move_be_after_tp1:
                            active["sl"] = tp1
                    if not active["hit_tp3"] and bar.high >= tp3:
                        active["hit_tp3"] = True
                        active["hours_to_tp3"] = max(0.25, (bar.open_time - active["entry_time"]) / 3_600_000.0)
                        active["realized_r"] += w3 * tp3_r
                        active["remaining"] = 0.0
                        closed_now = True
            else:
                # SHORT
                if bar.high >= sl:
                    rem = active["remaining"]
                    exit_r = (entry - sl) / r_dist
                    active["realized_r"] += rem * exit_r
                    active["remaining"] = 0.0
                    closed_now = True
                else:
                    if not active["hit_tp1"] and bar.low <= tp1:
                        active["hit_tp1"] = True
                        active["hours_to_tp1"] = max(0.25, (bar.open_time - active["entry_time"]) / 3_600_000.0)
                        active["realized_r"] += w1 * tp1_r
                        active["remaining"] -= w1
                        if move_be_after_tp1:
                            active["sl"] = entry
                    if not active["hit_tp2"] and bar.low <= tp2:
                        active["hit_tp2"] = True
                        active["hours_to_tp2"] = max(0.25, (bar.open_time - active["entry_time"]) / 3_600_000.0)
                        active["realized_r"] += w2 * tp2_r
                        active["remaining"] -= w2
                        if move_be_after_tp1:
                            active["sl"] = tp1
                    if not active["hit_tp3"] and bar.low <= tp3:
                        active["hit_tp3"] = True
                        active["hours_to_tp3"] = max(0.25, (bar.open_time - active["entry_time"]) / 3_600_000.0)
                        active["realized_r"] += w3 * tp3_r
                        active["remaining"] = 0.0
                        closed_now = True

            if closed_now or i == n - 1:
                if not closed_now and active["remaining"] > 0:
                    # Cierre al final del periodo de backtest
                    exit_r = (
                        (bar.close - entry) / r_dist
                        if direction == "LONG"
                        else (entry - bar.close) / r_dist
                    )
                    active["realized_r"] += active["remaining"] * exit_r
                    outcome = "OPEN_CLOSE"
                elif active["hit_tp3"]:
                    outcome = "TP3"
                elif active["hit_tp2"]:
                    outcome = "TP2+Trail"
                elif active["hit_tp1"]:
                    outcome = "TP1+BE"
                else:
                    outcome = "SL"

                # Descontar comisiones en unidades de R
                round_trip_fee_pct = fee_pct_per_side * 2.0
                risk_pct = (r_dist / entry) * 100.0
                fee_in_r = round_trip_fee_pct / max(risk_pct, 0.1)
                net_r = active["realized_r"] - fee_in_r
                pnl_account_pct = net_r * risk_per_trade_pct

                equity = equity * (1.0 + pnl_account_pct / 100.0)
                if equity > peak_equity:
                    peak_equity = equity
                dd = ((peak_equity - equity) / peak_equity) * 100.0
                if dd > max_drawdown_pct:
                    max_drawdown_pct = dd

                trade_id += 1
                trades.append(
                    BacktestTrade(
                        id=trade_id,
                        symbol=symbol,
                        direction=direction,
                        score=active["score"],
                        entry_time=active["entry_time"],
                        exit_time=bar.open_time,
                        entry_price=fmt_price(entry),
                        stop_loss=fmt_price(active["orig_sl"]),
                        tp1=fmt_price(tp1),
                        tp2=fmt_price(tp2),
                        tp3=fmt_price(tp3),
                        hit_tp1=active["hit_tp1"],
                        hit_tp2=active["hit_tp2"],
                        hit_tp3=active["hit_tp3"],
                        outcome=outcome,
                        pnl_r=net_r,
                        pnl_account_pct=pnl_account_pct,
                        hours_to_tp1=active.get("hours_to_tp1"),
                        hours_to_tp2=active.get("hours_to_tp2"),
                        hours_to_tp3=active.get("hours_to_tp3"),
                    )
                )
                equity_curve.append({"time": bar.open_time // 1000, "equity": round(equity, 2)})
                active = None
                cooldown_until = i + 3  # Evitar re-entradas inmediatas en la misma vela
            continue

        # 2. Si no hay operación activa, evaluar nueva señal al cierre de la vela `i`
        if i < cooldown_until or i >= n - 2:
            continue

        htf_trend, htf_macro = get_htf_bias(htf_ind, htf_ptr)
        sig = evaluate_bar(
            symbol=symbol,
            timeframe=timeframe,
            htf_timeframe=htf_tf,
            ltf_candles=ltf_candles,
            ltf_ind=ltf_ind,
            i=i,
            htf_trend=htf_trend,
            htf_macro_aligned=htf_macro,
            tp1_r=tp1_r,
            tp2_r=tp2_r,
            tp3_r=tp3_r,
            min_score=min_score,
        )

        if sig.direction in ("LONG", "SHORT"):
            entry_price = ltf_candles[i + 1].open  # Entrada realista en apertura de la siguiente vela
            r_dist = abs(sig.price - sig.stop_loss)
            if r_dist <= 0:
                continue
            if sig.direction == "LONG":
                sl = entry_price - r_dist
                tp1 = entry_price + r_dist * tp1_r
                tp2 = entry_price + r_dist * tp2_r
                tp3 = entry_price + r_dist * tp3_r
            else:
                sl = entry_price + r_dist
                tp1 = entry_price - r_dist * tp1_r
                tp2 = entry_price - r_dist * tp2_r
                tp3 = entry_price - r_dist * tp3_r

            active = {
                "direction": sig.direction,
                "score": sig.score,
                "entry_time": ltf_candles[i + 1].open_time,
                "entry": entry_price,
                "orig_sl": sl,
                "sl": sl,
                "r_dist": r_dist,
                "tp1": tp1,
                "tp2": tp2,
                "tp3": tp3,
                "hit_tp1": False,
                "hit_tp2": False,
                "hit_tp3": False,
                "remaining": 1.0,
                "realized_r": 0.0,
            }

    total = len(trades)
    wins = sum(1 for t in trades if t.pnl_r > 0)
    losses = sum(1 for t in trades if t.pnl_r <= 0)
    tp1_hits = sum(1 for t in trades if t.hit_tp1)
    tp2_hits = sum(1 for t in trades if t.hit_tp2)
    tp3_hits = sum(1 for t in trades if t.hit_tp3)

    gross_profit_r = sum(t.pnl_r for t in trades if t.pnl_r > 0)
    gross_loss_r = abs(sum(t.pnl_r for t in trades if t.pnl_r < 0))
    profit_factor = (
        round(gross_profit_r / gross_loss_r, 2)
        if gross_loss_r > 0
        else (round(gross_profit_r, 2) if gross_profit_r > 0 else 0.0)
    )
    expectancy_r = round(sum(t.pnl_r for t in trades) / total, 2) if total > 0 else 0.0

    h1_vals = [t.hours_to_tp1 for t in trades if t.hours_to_tp1 is not None]
    h2_vals = [t.hours_to_tp2 for t in trades if t.hours_to_tp2 is not None]
    h3_vals = [t.hours_to_tp3 for t in trades if t.hours_to_tp3 is not None]

    summary = {
        "total_trades": total,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round((wins / total) * 100.0, 1) if total > 0 else 0.0,
        "tp1_rate_pct": round((tp1_hits / total) * 100.0, 1) if total > 0 else 0.0,
        "tp2_rate_pct": round((tp2_hits / total) * 100.0, 1) if total > 0 else 0.0,
        "tp3_rate_pct": round((tp3_hits / total) * 100.0, 1) if total > 0 else 0.0,
        "tp1_hits": tp1_hits,
        "tp2_hits": tp2_hits,
        "tp3_hits": tp3_hits,
        "avg_hours_tp1": round(float(np.median(h1_vals)), 1) if h1_vals else None,
        "avg_hours_tp2": round(float(np.median(h2_vals)), 1) if h2_vals else None,
        "avg_hours_tp3": round(float(np.median(h3_vals)), 1) if h3_vals else None,
        "profit_factor": profit_factor,
        "expectancy_r": expectancy_r,
        "net_return_pct": round(equity - 100.0, 2),
        "max_drawdown_pct": round(max_drawdown_pct, 2),
        "candles_analyzed": n,
        "start_time": ltf_candles[start_idx].open_time,
        "end_time": ltf_candles[-1].open_time,
    }

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "htf_timeframe": htf_tf,
        "summary": summary,
        "equity_curve": equity_curve,
        "trades": [t.to_dict() for t in reversed(trades)],
    }
