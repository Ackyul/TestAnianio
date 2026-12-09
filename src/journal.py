"""
Persistencia local del diario de operaciones (Mis Entradas) en data/trades_journal.json.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
JOURNAL_FILE = DATA_DIR / "trades_journal.json"

_LOCK = threading.Lock()


def _ensure_file() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not JOURNAL_FILE.exists():
        JOURNAL_FILE.write_text("[]", encoding="utf-8")


def load_trades() -> List[Dict]:
    with _LOCK:
        _ensure_file()
        try:
            data = json.loads(JOURNAL_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []


def save_trades(trades: List[Dict]) -> None:
    with _LOCK:
        _ensure_file()
        JOURNAL_FILE.write_text(
            json.dumps(trades, indent=2, ensure_ascii=False), encoding="utf-8"
        )


def add_trade(payload: Dict) -> Dict:
    trades = load_trades()
    now_ms = int(time.time() * 1000)
    trade = {
        "id": uuid.uuid4().hex[:10],
        "created_at": now_ms,
        "closed_at": None,
        "symbol": str(payload["symbol"]).upper().strip(),
        "direction": str(payload["direction"]).upper().strip(),
        "timeframe": str(payload.get("timeframe", "1h")),
        "score": int(payload.get("score", 0)),
        "entry_price": float(payload["entry_price"]),
        "stop_loss": float(payload["stop_loss"]),
        "tp1": float(payload["tp1"]),
        "tp2": float(payload["tp2"]),
        "tp3": float(payload["tp3"]),
        "leverage": int(payload.get("leverage", 5)),
        "margin_usdt": float(payload.get("margin_usdt", 0.0)),
        "notes": str(payload.get("notes", "")).strip(),
        "status": "OPEN",  # OPEN, TP1, TP2, TP3, BE, SL, CLOSED
        "exit_price": None,
        "pnl_pct": None,
        "pnl_usdt": None,
    }
    trades.insert(0, trade)
    save_trades(trades)
    return trade


def update_trade(trade_id: str, updates: Dict) -> Optional[Dict]:
    trades = load_trades()
    target = None
    for t in trades:
        if t["id"] == trade_id:
            target = t
            break
    if target is None:
        return None

    status = updates.get("status")
    if status:
        target["status"] = str(status).upper()
        if target["status"] != "OPEN" and target.get("closed_at") is None:
            target["closed_at"] = int(time.time() * 1000)
        elif target["status"] == "OPEN":
            target["closed_at"] = None
            target["exit_price"] = None
            target["pnl_pct"] = None
            target["pnl_usdt"] = None

    if "notes" in updates and updates["notes"] is not None:
        target["notes"] = str(updates["notes"]).strip()

    if "margin_usdt" in updates and updates["margin_usdt"] is not None:
        target["margin_usdt"] = float(updates["margin_usdt"])

    if "exit_price" in updates and updates["exit_price"] is not None:
        exit_p = float(updates["exit_price"])
        target["exit_price"] = exit_p
        entry = float(target["entry_price"])
        lev = int(target.get("leverage", 1))
        margin = float(target.get("margin_usdt", 0.0))
        if entry > 0:
            raw_pct = (
                ((exit_p - entry) / entry) * 100.0
                if target["direction"] == "LONG"
                else ((entry - exit_p) / entry) * 100.0
            )
            roe_pct = raw_pct * lev
            target["pnl_pct"] = round(roe_pct, 2)
            target["pnl_usdt"] = round(margin * (roe_pct / 100.0), 2) if margin > 0 else 0.0

    save_trades(trades)
    return target


def delete_trade(trade_id: str) -> bool:
    trades = load_trades()
    new_trades = [t for t in trades if t["id"] != trade_id]
    if len(new_trades) == len(trades):
        return False
    save_trades(new_trades)
    return True
