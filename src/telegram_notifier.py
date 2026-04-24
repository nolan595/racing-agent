"""
Telegram bot — sends tips to your phone.
"""
import os
import requests
from datetime import datetime


class TelegramNotifier:
    def __init__(self):
        self.token = os.environ["TELEGRAM_BOT_TOKEN"]
        self.chat_id = os.environ["TELEGRAM_CHAT_ID"]

    def _send(self, text: str) -> None:
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        requests.post(url, json={
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=10)

    def send_tip(self, suggestion, point_size_eur: float, mode: str) -> None:
        stake_eur = suggestion.stake_points * point_size_eur
        mode_tag = "📝 PAPER" if mode == "paper" else "💰 LIVE"

        emoji = {
            "steam": "🚂", "each_way": "↔️",
            "double": "🔗", "outlier": "👁️",
        }[suggestion.signal]

        lines = [
            f"{emoji} <b>{suggestion.race}</b>  {mode_tag}",
            f"<b>{suggestion.horse}</b> @ {suggestion.price:.2f}",
            f"Bet: {suggestion.bet_type.replace('_', ' ')} — "
            f"{suggestion.stake_points}pt (€{stake_eur:.2f})",
            f"Edge: +{suggestion.edge_pct:.1f}%",
            f"<i>{suggestion.rationale}</i>",
        ]
        if suggestion.signal == "double" and suggestion.extra:
            a = suggestion.extra["leg_a"]
            b = suggestion.extra["leg_b"]
            lines.append(f"Leg A: {a['horse']} @ {a['price']:.2f} ({a['race']})")
            lines.append(f"Leg B: {b['horse']} @ {b['price']:.2f} ({b['race']})")
        self._send("\n".join(lines))

    def send_no_bets_today(self, races_scanned: int) -> None:
        self._send(
            f"☕ Nothing worth betting today.\n"
            f"Scanned {races_scanned} UK/IRE races. "
            f"No signals cleared the edge threshold."
        )

    def send_weekly_summary(self, stats: dict) -> None:
        lines = ["📊 <b>Weekly Summary</b>", ""]
        for signal, s in stats.items():
            if s["bets"] == 0:
                continue
            roi_sign = "+" if s["roi_pct"] >= 0 else ""
            lines.append(
                f"<b>{signal}</b>: {s['wins']}/{s['bets']} "
                f"({s['strike_rate']*100:.0f}%) — "
                f"ROI {roi_sign}{s['roi_pct']:.1f}%"
            )
        lines.append("")
        lines.append(f"Overall P&L: €{stats['_total']['pnl_eur']:+.2f}")
        self._send("\n".join(lines))

    def send_startup(self) -> None:
        self._send(
            f"✅ Racing agent online — {datetime.now():%Y-%m-%d %H:%M}\n"
            f"Watching UK & Irish races. Tips land ~20min before each off."
        )
