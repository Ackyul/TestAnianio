"""
Vigilante 24/7 para GitHub Actions (PC apagada, 0 gasto en Vercel).
Revisa cada ~5 minutos las velas de 5m de las monedas más activas de Binance Futuros
y envía notificaciones Push gratuitas a tu celular vía ntfy.sh cuando detecta una explosión
tipo PARTI (caída/subida violenta con volumen anormal >= 3.5x).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import sys
from typing import List, Optional

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.binance_client import BinanceClient  # noqa: E402
from src.explosions import compute_explosion_levels  # noqa: E402


def send_ntfy(topic: str, title: str, message: str, priority: str = "high", tags: str = "rotating_light") -> bool:
    url = f"https://ntfy.sh/{topic.strip()}"
    try:
        resp = requests.post(
            url,
            data=message.encode("utf-8"),
            headers={
                "Title": title.encode("ascii", "ignore").decode("ascii") or "Binance Signal Lab",
                "Priority": priority,
                "Tags": tags,
            },
            timeout=10,
        )
        print(f"ntfy [{resp.status_code}]: {title}")
        return 200 <= resp.status_code < 300
    except Exception as exc:
        print(f"Error ntfy: {exc}")
        return False


def inspect_symbol(client: BinanceClient, pair: dict, min_move_pct: float, min_vol_ratio: float) -> Optional[dict]:
    sym = pair["symbol"]
    try:
        c5 = client.get_klines(sym, interval="5m", limit=20, ttl=0.0)
        if len(c5) < 16:
            return None
        # Revisar la última vela 5m recién cerrada (c5[-2]) y la vela actual en curso (c5[-1])
        prev_vols = [c.volume for c in c5[-17:-2]]
        avg_vol = sum(prev_vols) / max(1, len(prev_vols))
        if avg_vol <= 0:
            return None

        c_closed = c5[-2]
        c_live = c5[-1]
        pct_closed = (c_closed.close - c_closed.open) / c_closed.open * 100.0 if c_closed.open > 0 else 0.0
        pct_live = (c_live.close - c_live.open) / c_live.open * 100.0 if c_live.open > 0 else 0.0
        pct_10m = (c_live.close - c_closed.open) / c_closed.open * 100.0 if c_closed.open > 0 else 0.0

        # Elegir el impulso más fuerte entre la vela cerrada 5m y la actual
        best_pct = pct_live if abs(pct_live) >= abs(pct_closed) else pct_closed
        vol_ratio = max(c_closed.volume, c_live.volume) / avg_vol

        triggered = (abs(best_pct) >= min_move_pct and vol_ratio >= min_vol_ratio) or (
            abs(pct_10m) >= (min_move_pct * 1.45) and vol_ratio >= (min_vol_ratio * 0.85)
        )
        if not triggered:
            return None

        move_display = best_pct if abs(best_pct) >= min_move_pct else pct_10m
        direction = "DUMP" if move_display < 0 else "PUMP"
        abs_mv = abs(move_display)
        # Auto-ignorar monedas ya extendidas (>= 7.5%) o velas con mecha gigante de rebote (>45%)
        if abs_mv >= 7.5:
            return None
        rng = c_live.high - c_live.low
        if rng > 0:
            if direction == "DUMP" and ((min(c_live.open, c_live.close) - c_live.low) / rng) > 0.45:
                return None
            if direction == "PUMP" and ((c_live.high - max(c_live.open, c_live.close)) / rng) > 0.45:
                return None

        stage = "ARRANQUE TEMPRANO" if abs_mv < 4.5 else "IMPULSO FUERTE"

        levels = compute_explosion_levels(c_live.close, direction, c5)
        return {
            "symbol": sym,
            "direction": direction,
            "price": c_live.close,
            "pct_move": round(move_display, 2),
            "vol_ratio": round(vol_ratio, 1),
            "stage": stage,
            "volume_m": round(pair.get("volume_usdt", 0.0) / 1_000_000.0, 1),
            **levels,
        }
    except Exception:
        return None


def main() -> int:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        print("NTFY_TOPIC no configurado en GitHub Secrets. Agrega el secret NTFY_TOPIC para activar alertas al celular.")
        return 0

    min_move_pct = float(os.environ.get("MIN_MOVE_PCT", "2.5"))
    min_vol_ratio = float(os.environ.get("MIN_VOL_RATIO", "3.5"))
    client = BinanceClient()

    pairs = client.get_all_active_futures(mode="movers", min_volume_usdt=1_000_000.0)
    targets = pairs[:85]
    print(f"Escaneando {len(targets)} pares activos de Binance Futuros (fuente: {client.source_mode})...")

    hits: List[dict] = []
    with ThreadPoolExecutor(max_workers=18) as pool:
        futs = [pool.submit(inspect_symbol, client, p, min_move_pct, min_vol_ratio) for p in targets]
        for fut in as_completed(futs):
            res = fut.result()
            if res is not None:
                hits.append(res)

    hits.sort(key=lambda x: abs(x["pct_move"]), reverse=True)
    print(f"Explosiones detectadas: {len(hits)}")

    if not hits:
        return 0

    # Si >= 5 monedas explotan a la vez (movimiento brusco de BTC), mandar 1 solo resumen para no spamear
    if len(hits) >= 5:
        dumps = sum(1 for h in hits if h["direction"] == "DUMP")
        pumps = len(hits) - dumps
        side = "CAIDA MASIVA" if dumps >= pumps else "SUBIDA MASIVA"
        lines = [
            f"- {h['symbol']} ({h['direction']} {h['pct_move']:+.2f}% | Vol {h['vol_ratio']}x | Precio {h['price']})"
            for h in hits[:6]
        ]
        send_ntfy(
            topic=topic,
            title=f"MERCADO EN MOVIMIENTO: {side} ({len(hits)} monedas)",
            message="Varias monedas se movieron juntas (revisa BTC primero):\n" + "\n".join(lines),
            priority="urgent",
            tags="warning",
        )
        return 0

    # Enviar hasta 3 alertas individuales con Entrada, SL, TP1, TP2 y TP3 completos
    for h in hits[:3]:
        tag = "chart_with_downwards_trend" if h["direction"] == "DUMP" else "rocket"
        title = f"{h['trade_dir']} 5m: {h['symbol']} ({h['pct_move']:+.2f}% | Vol {h['vol_ratio']}x)"
        body = (
            f"Entrada: {h['entry_low']} - {h['entry_high']} (Actual: {h['price']})\n"
            f"Stop Loss (-{h['risk_pct']}%): {h['stop_loss']}\n"
            f"TP1 (40% + BE): {h['tp1']}\n"
            f"TP2 (35%): {h['tp2']} | TP3 (25%): {h['tp3']}\n"
            f"Apalanc. Seguro: {h['suggested_leverage']}x (Max {h['max_safe_leverage']}x) | {h['stage']} | Vol 24h: ${h['volume_m']}M"
        )
        send_ntfy(
            topic=topic,
            title=title,
            message=body,
            priority="urgent" if abs(h["pct_move"]) >= 4.0 else "high",
            tags=tag,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
