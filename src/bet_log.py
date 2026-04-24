"""
CSV-based bet ledger. Records every suggestion, settles them from Betfair
results, and computes ROI per signal type. This is the learning loop:
weekly summary tells us which signals work, config thresholds can be tuned
from observed data.
"""
import csv
from pathlib import Path
from datetime import datetime, date, timedelta
from typing import Optional

LOG_DIR = Path(__file__).parent.parent / "data"
LOG_DIR.mkdir(exist_ok=True)
LEDGER = LOG_DIR / "bets.csv"

FIELDS = [
    "timestamp", "mode", "signal", "race", "horse", "selection_id",
    "market_id", "price", "edge_pct", "stake_points", "bet_type",
    "rationale", "status", "pnl_points",
]


def _ensure_file():
    if not LEDGER.exists():
        with open(LEDGER, "w", newline="") as f:
            csv.DictWriter(f, fieldnames=FIELDS).writeheader()


class BetLog:
    def __init__(self):
        _ensure_file()

    def record_suggestion(self, suggestion, mode: str,
                          selection_id: Optional[str] = None,
                          market_id: Optional[str] = None) -> None:
        with open(LEDGER, "a", newline="") as f:
            csv.DictWriter(f, fieldnames=FIELDS).writerow({
                "timestamp": datetime.utcnow().isoformat(),
                "mode": mode,
                "signal": suggestion.signal,
                "race": suggestion.race,
                "horse": suggestion.horse,
                "selection_id": selection_id or "",
                "market_id": market_id or "",
                "price": suggestion.price,
                "edge_pct": suggestion.edge_pct,
                "stake_points": suggestion.stake_points,
                "bet_type": suggestion.bet_type,
                "rationale": suggestion.rationale,
                "status": "pending",
                "pnl_points": "",
            })

    def _read_all(self) -> list[dict]:
        with open(LEDGER) as f:
            return list(csv.DictReader(f))

    def _write_all(self, rows: list[dict]) -> None:
        with open(LEDGER, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows)

    def count_today_suggestions(self) -> int:
        today = date.today().isoformat()
        return sum(1 for r in self._read_all()
                   if r["timestamp"].startswith(today) and r["mode"] != "shadow")

    def settle_pending(self, bf) -> None:
        """
        Look up pending bets whose races have finished, pull the Betfair
        result, and compute P&L in points. Simplified — real settlement
        requires mapping Betfair's winner data back to our selections.
        Left as a stub method so you can see the structure; Betfair's
        listMarketBookHistorical or the results feed plugs in here.
        """
        # Intentional stub: implementation hooks into
        # bf._post("listClearedOrders/", ...) or listMarketBook for
        # settled markets. Kept simple here to avoid unverified details.
        pass

    def weekly_stats(self) -> dict:
        """Aggregate last 7 days of settled bets per signal."""
        cutoff = datetime.utcnow() - timedelta(days=7)
        rows = [r for r in self._read_all()
                if datetime.fromisoformat(r["timestamp"]) > cutoff
                and r["status"] == "settled"]

        stats = {}
        total_pnl = 0.0
        total_bets = 0
        for r in rows:
            sig = r["signal"]
            pnl = float(r["pnl_points"] or 0)
            s = stats.setdefault(sig, {"bets": 0, "wins": 0, "pnl_points": 0.0})
            s["bets"] += 1
            if pnl > 0:
                s["wins"] += 1
            s["pnl_points"] += pnl
            total_pnl += pnl
            total_bets += 1

        for sig, s in stats.items():
            staked = sum(float(r["stake_points"]) for r in rows if r["signal"] == sig)
            s["strike_rate"] = s["wins"] / s["bets"] if s["bets"] else 0
            s["roi_pct"] = (s["pnl_points"] / staked * 100) if staked else 0

        stats["_total"] = {
            "bets": total_bets,
            "pnl_points": total_pnl,
            "pnl_eur": total_pnl * 0.50,  # TODO read from config
        }
        return stats
