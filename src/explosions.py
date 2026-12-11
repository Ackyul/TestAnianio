"""
Detector en tiempo real de Explosiones (Dumps/Pumps rápidos en 1-5 min)
y envío gratuito de notificaciones Push al celular vía ntfy.sh (0 cuota Vercel).
"""

from __future__ import annotations

from collections import deque
import json
from pathlib import Path
import threading
import time
from typing import Deque, Dict, List, Optional, Tuple

import requests

from .binance_client import EXCLUDED_PREFIXES

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_PATH = DATA_DIR / "alerts_config.json"

DEFAULT_CONFIG = {
    "enabled": False,
    "ntfy_topic": "",
    "min_move_pct": 2.2,
    "min_vol_ratio": 3.0,
    "cooldown_minutes": 15,
}


def _price_decimals(ref_price: float) -> int:
    if ref_price >= 1000:
        return 2
    if ref_price >= 10:
        return 3
    if ref_price >= 1:
        return 4
    if ref_price >= 0.05:
        return 5
    return 6


def compute_explosion_levels(price: float, direction: str, c5: list) -> dict:
    """Calcula Zona de Entrada, Stop Loss, TP1/TP2/TP3 y apalancamiento seguro para una explosión 5m."""
    dec = _price_decimals(price)
    atr = price * 0.012
    if len(c5) >= 10:
        trs = []
        for idx in range(1, len(c5)):
            h, l, pc = c5[idx].high, c5[idx].low, c5[idx - 1].close
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        if trs:
            atr = sum(trs[-14:]) / min(14, len(trs))

    # Riesgo entre 0.8% y 3.2% basado en ATR real de 5m
    risk_dist = max(price * 0.008, min(price * 0.032, atr * 1.65))
    band = max(price * 0.001, atr * 0.22)
    trade_dir = "SHORT" if direction == "DUMP" else "LONG"

    if trade_dir == "LONG":
        entry_low = round(price - band, dec)
        entry_high = round(price + band * 0.4, dec)
        stop_loss = round(price - risk_dist, dec)
        tp1 = round(price + risk_dist * 1.2, dec)
        tp2 = round(price + risk_dist * 2.2, dec)
        tp3 = round(price + risk_dist * 3.5, dec)
    else:
        entry_low = round(price - band * 0.4, dec)
        entry_high = round(price + band, dec)
        stop_loss = round(price + risk_dist, dec)
        tp1 = round(price - risk_dist * 1.2, dec)
        tp2 = round(price - risk_dist * 2.2, dec)
        tp3 = round(price - risk_dist * 3.5, dec)

    risk_pct = round(risk_dist / price * 100.0, 2) if price > 0 else 1.5
    max_safe = max(2, min(30, int(55.0 / max(risk_pct, 0.5))))
    suggested = max(2, min(10, int(14.0 / max(risk_pct, 0.5))))

    return {
        "trade_dir": trade_dir,
        "timeframe": "5m",
        "entry_low": entry_low,
        "entry_high": entry_high,
        "stop_loss": stop_loss,
        "tp1": tp1,
        "tp2": tp2,
        "tp3": tp3,
        "risk_pct": risk_pct,
        "rr_tp1": 1.2,
        "rr_tp2": 2.2,
        "rr_tp3": 3.5,
        "suggested_leverage": suggested,
        "max_safe_leverage": max_safe,
    }


class ExplosionMonitor:
    def __init__(self, is_vercel: bool = False):
        self.is_vercel = is_vercel
        self._lock = threading.Lock()
        # symbol -> deque of (timestamp_sec, price)
        self._history: Dict[str, Deque[Tuple[float, float]]] = {}
        self._last_alerts: Dict[str, float] = {}
        self._pinned: Dict[str, dict] = {}
        self._latest_events: List[dict] = []
        self._last_poll_ts: float = 0.0
        self._config: dict = self._load_config()
        self._bg_started = False

    def _load_config(self) -> dict:
        cfg = dict(DEFAULT_CONFIG)
        if self.is_vercel:
            return cfg
        try:
            if CONFIG_PATH.exists():
                loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg.update(loaded)
        except Exception:
            pass
        return cfg

    def get_config(self) -> dict:
        with self._lock:
            return dict(self._config)

    def save_config(self, updates: dict) -> dict:
        with self._lock:
            for k in ("enabled", "ntfy_topic", "min_move_pct", "min_vol_ratio", "cooldown_minutes"):
                if k in updates and updates[k] is not None:
                    self._config[k] = updates[k]
            self._config["ntfy_topic"] = str(self._config.get("ntfy_topic", "")).strip()
            self._config["min_move_pct"] = max(1.0, min(15.0, float(self._config.get("min_move_pct", 2.2))))
            self._config["min_vol_ratio"] = max(1.5, min(20.0, float(self._config.get("min_vol_ratio", 3.0))))
            self._config["cooldown_minutes"] = max(3, min(120, int(self._config.get("cooldown_minutes", 15))))
            cfg_copy = dict(self._config)

        if not self.is_vercel:
            try:
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                CONFIG_PATH.write_text(json.dumps(cfg_copy, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
        return cfg_copy

    def send_ntfy(
        self,
        title: str,
        message: str,
        topic: Optional[str] = None,
        priority: str = "high",
        tags: str = "rotating_light",
    ) -> Tuple[bool, str]:
        target_topic = (topic if topic is not None else self._config.get("ntfy_topic", "")).strip()
        if not target_topic:
            return False, "Falta configurar tu tema privado de ntfy."
        url = f"https://ntfy.sh/{target_topic}"
        try:
            resp = requests.post(
                url,
                data=message.encode("utf-8"),
                headers={
                    "Title": title.encode("ascii", "ignore").decode("ascii") or "Binance Signal Lab",
                    "Priority": priority,
                    "Tags": tags,
                },
                timeout=8,
            )
            if 200 <= resp.status_code < 300:
                return True, f"Enviado correctamente a ntfy.sh/{target_topic}"
            return False, f"ntfy HTTP {resp.status_code}: {resp.text[:120]}"
        except Exception as exc:
            return False, f"Error enviando a ntfy: {exc}"

    def poll_once(self, client, notify: bool = True) -> dict:
        """
        Toma una foto de precios de TODOS los 522 pares de Binance Futuros en 1 sola llamada,
        detecta movimientos bruscos en <= 5 min, valida volumen en 5m y envía alerta push si aplica.
        """
        now = time.time()
        valid_futures = client.get_futures_symbols_set()
        try:
            raw_prices = client._request_json("/fapi/v1/ticker/price", "/api/v3/ticker/price", {})
        except Exception:
            raw_prices = []

        price_map: Dict[str, float] = {}
        if isinstance(raw_prices, list):
            for row in raw_prices:
                sym = str(row.get("symbol", ""))
                if not sym.endswith("USDT") or "_" in sym or sym not in valid_futures:
                    continue
                if any(sym.startswith(p) for p in EXCLUDED_PREFIXES):
                    continue
                try:
                    p = float(row.get("price", 0.0))
                except (TypeError, ValueError):
                    continue
                if p > 0:
                    price_map[sym] = p

        cfg = self.get_config()
        display_min_pct = max(1.5, float(cfg.get("min_move_pct", 2.2)) * 0.75)
        alert_min_pct = float(cfg.get("min_move_pct", 2.2))
        min_vol_ratio = float(cfg.get("min_vol_ratio", 3.0))
        cooldown_sec = int(cfg.get("cooldown_minutes", 15)) * 60

        movers: List[dict] = []
        with self._lock:
            for sym, price in price_map.items():
                dq = self._history.get(sym)
                if dq is None:
                    dq = deque(maxlen=24)
                    self._history[sym] = dq
                dq.append((now, price))

                # Eliminar muestras más viejas de 6 minutos
                while dq and now - dq[0][0] > 360.0:
                    dq.popleft()

                if len(dq) >= 2:
                    old_ts, old_price = dq[0]
                    elapsed_s = max(1.0, now - old_ts)
                    if old_price > 0 and elapsed_s >= 25.0:
                        pct = (price - old_price) / old_price * 100.0
                        if abs(pct) >= display_min_pct:
                            movers.append(
                                {
                                    "symbol": sym,
                                    "price": price,
                                    "old_price": old_price,
                                    "pct_move": round(pct, 2),
                                    "window_sec": int(round(elapsed_s)),
                                    "direction": "DUMP" if pct < 0 else "PUMP",
                                }
                            )

        movers.sort(key=lambda x: abs(x["pct_move"]), reverse=True)
        top_movers = movers[:12]

        # Enriquecer los candidatos con volumen real de velas 5m + filtro estricto (solo operables)
        enriched: List[dict] = []
        filtered_out = 0
        for m in top_movers:
            sym = m["symbol"]
            vol_ratio = 1.0
            candle_5m_pct = m["pct_move"]
            c5 = []
            wick_rejected = False
            try:
                c5 = client.get_klines(sym, interval="5m", limit=20, ttl=15.0)
                if len(c5) >= 10:
                    vols = [c.volume for c in c5[:-1]]
                    avg_v = sum(vols[-15:]) / max(1, len(vols[-15:]))
                    cur_v = max(c5[-1].volume, c5[-2].volume)
                    vol_ratio = round(cur_v / avg_v, 2) if avg_v > 0 else 1.0
                    c_last = c5[-1]
                    if c_last.open > 0:
                        candle_5m_pct = round((c_last.close - c_last.open) / c_last.open * 100.0, 2)
                    # Filtrar automáticamente velas que ya rebotaron con mecha gigante (>45% del rango)
                    rng = c_last.high - c_last.low
                    if rng > 0:
                        if m["direction"] == "DUMP":
                            lower_wick = (min(c_last.open, c_last.close) - c_last.low) / rng
                            if lower_wick > 0.45:
                                wick_rejected = True
                        else:
                            upper_wick = (c_last.high - max(c_last.open, c_last.close)) / rng
                            if upper_wick > 0.45:
                                wick_rejected = True
            except Exception:
                pass

            abs_mv = max(abs(m["pct_move"]), abs(candle_5m_pct))
            # Auto-ignorar ruido (<3x vol), monedas ya extendidas (>=7.5%) y mechas de rechazo
            if vol_ratio < min_vol_ratio or abs_mv >= 7.5 or wick_rejected:
                filtered_out += 1
                continue

            if abs_mv < 4.0:
                stage = "ARRANQUE_TEMPRANO"
                stage_label = "⚡ ARRANQUE TEMPRANO"
            else:
                stage = "IMPULSO_FUERTE"
                stage_label = "🔥 IMPULSO FUERTE"

            levels = compute_explosion_levels(m["price"], m["direction"], c5)
            ev = {
                "symbol": sym,
                "direction": levels["trade_dir"],
                "explosion_type": m["direction"],
                "price": m["price"],
                "current_price": m["price"],
                "pct_move": m["pct_move"],
                "candle_5m_pct": candle_5m_pct,
                "window_sec": m["window_sec"],
                "vol_ratio": vol_ratio,
                "stage": stage,
                "stage_label": stage_label,
                "detected_at": int(now * 1000),
                **levels,
            }
            enriched.append(ev)

            # Enviar Push al celular con Entrada, SL, TP1, TP2, TP3 completos
            if (
                notify
                and cfg.get("enabled")
                and cfg.get("ntfy_topic")
                and abs(m["pct_move"]) >= alert_min_pct
                and vol_ratio >= min_vol_ratio
            ):
                last_sent = self._last_alerts.get(sym, 0.0)
                if now - last_sent >= cooldown_sec:
                    self._last_alerts[sym] = now
                    mins_txt = f"{max(1, round(m['window_sec'] / 60))}m"
                    tag = "chart_with_downwards_trend" if m["direction"] == "DUMP" else "rocket"
                    title = f"{levels['trade_dir']} {sym} ({m['pct_move']:+.2f}% en {mins_txt} | Vol {vol_ratio}x)"
                    body = (
                        f"Entrada: {levels['entry_low']} - {levels['entry_high']} (Actual: {m['price']})\n"
                        f"Stop Loss (-{levels['risk_pct']}%): {levels['stop_loss']}\n"
                        f"TP1 (40% + BE): {levels['tp1']}\n"
                        f"TP2 (35%): {levels['tp2']} | TP3 (25%): {levels['tp3']}\n"
                        f"Apalanc. Seguro: {levels['suggested_leverage']}x (Max {levels['max_safe_leverage']}x) | {stage_label}"
                    )
                    self.send_ntfy(title=title, message=body, priority="urgent" if abs_mv >= 3.5 else "high", tags=tag)

        with self._lock:
            # Fijar nuevas explosiones con niveles congelados (no desaparecen al refrescar durante 10 min)
            for ev in enriched:
                sym = ev["symbol"]
                if sym not in self._pinned:
                    ev["pinned_ts"] = now
                    ev["live_status"] = "ACTIVA"
                    ev["live_status_label"] = "🟢 ACTIVA (Niveles fijos)"
                    self._pinned[sym] = ev

            # Actualizar precio en vivo y estado (ACTIVA / TP1 / SL) de todas las fijadas (TTL 10 min)
            active_list: List[dict] = []
            expired_syms: List[str] = []
            for sym, ev in self._pinned.items():
                age_s = now - float(ev.get("pinned_ts", now))
                if age_s > 600.0:
                    expired_syms.append(sym)
                    continue
                cur_p = price_map.get(sym, ev.get("current_price", ev["price"]))
                ev["current_price"] = cur_p
                ev["age_sec"] = int(age_s)
                if ev.get("live_status") == "ACTIVA":
                    if ev["direction"] == "LONG":
                        if cur_p >= ev["tp1"]:
                            ev["live_status"] = "TP1_HIT"
                            ev["live_status_label"] = "✅ TP1 ALCANZADO"
                        elif cur_p <= ev["stop_loss"]:
                            ev["live_status"] = "SL_HIT"
                            ev["live_status_label"] = "🛑 SL TOCADO"
                    else:
                        if cur_p <= ev["tp1"]:
                            ev["live_status"] = "TP1_HIT"
                            ev["live_status_label"] = "✅ TP1 ALCANZADO"
                        elif cur_p >= ev["stop_loss"]:
                            ev["live_status"] = "SL_HIT"
                            ev["live_status_label"] = "🛑 SL TOCADO"
                active_list.append(dict(ev))

            for sym in expired_syms:
                self._pinned.pop(sym, None)

            # Ordenar: primero las ACTIVAS más recientes, luego las ya resueltas
            active_list.sort(
                key=lambda x: (0 if x.get("live_status") == "ACTIVA" else 1, x.get("age_sec", 999))
            )

            self._latest_events = active_list
            self._last_poll_ts = now
            warmup_sec = 0
            if self._history:
                sample_dq = next(iter(self._history.values()))
                if len(sample_dq) >= 2:
                    warmup_sec = int(now - sample_dq[0][0])

        return {
            "tracked_pairs": len(price_map),
            "warmup_sec": warmup_sec,
            "events": active_list,
            "last_poll_ts": int(now * 1000),
            "config": cfg,
        }

    def start_background_watcher(self, client, interval_sec: int = 20) -> None:
        if self.is_vercel or self._bg_started:
            return
        self._bg_started = True

        def _loop():
            while True:
                try:
                    self.poll_once(client, notify=True)
                except Exception:
                    pass
                time.sleep(interval_sec)

        t = threading.Thread(target=_loop, name="explosion-watcher", daemon=True)
        t.start()
