"""
Main loop. Runs continuously. For each race:
  - pulls prices at T-45min (baseline)
  - pulls prices at T-20min, runs signals, sends tips
  - after race: pulls result, settles bets, logs to CSV for learning loop
Sunday 21:00 UTC: sends weekly summary.
"""
import os
import time
import yaml
import logging
from datetime import datetime, date, timedelta
from pathlib import Path

from betfair_client import BetfairClient
from signals import (
    detect_steam_movers, detect_each_way_value,
    find_double_combinations, detect_market_outliers,
)
from telegram_notifier import TelegramNotifier
from bet_log import BetLog

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("racing-agent")

CONFIG_PATH = Path(__file__).parent.parent / "config" / "config.yaml"


def load_config() -> dict:
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)


def current_mode(cfg: dict) -> str:
    """Auto-flip from paper to live on the configured date."""
    if cfg["mode"]["current"] == "live":
        return "live"
    switch_date = datetime.fromisoformat(cfg["mode"]["paper_trade_until"]).date()
    return "live" if date.today() >= switch_date else "paper"


def extract_runner_data(market: dict, book: dict, race_label: str) -> list[dict]:
    """Merge catalogue + live prices into a flat structure for signal code."""
    books_by_id = {r["selectionId"]: r for r in book.get("runners", [])}
    out = []
    for runner in market["runners"]:
        sid = runner["selectionId"]
        b = books_by_id.get(sid, {})
        ex = b.get("ex", {})
        best_back = ex["availableToBack"][0]["price"] if ex.get("availableToBack") else None
        out.append({
            "selection_id": sid,
            "name": runner["runnerName"],
            "best_back": best_back,
            "traded_volume": b.get("totalMatched", 0),
            "race_label": race_label,
        })
    return out


def process_race(bf: BetfairClient, market: dict, price_history: dict,
                 cfg: dict, tg: TelegramNotifier, book_log: BetLog,
                 mode: str) -> list:
    """Run all signals on a single race. Return list of suggestions."""
    market_id = market["marketId"]
    start = datetime.fromisoformat(market["marketStartTime"].replace("Z", "+00:00"))
    race_label = f"{start:%H:%M} {market['event']['venue']}"

    books = bf.get_live_prices([market_id])
    if not books:
        return []
    runners = extract_runner_data(market, books[0], race_label)

    # Cache prior prices for steam/outlier detection
    prior = price_history.get(market_id, {})

    suggestions = []

    if cfg["signals"]["steam_movers"]["enabled"]:
        suggestions += detect_steam_movers(runners, prior, cfg["signals"]["steam_movers"])

    if cfg["signals"]["each_way_value"]["enabled"]:
        place_market = bf.get_place_market_for(market["event"]["id"])
        if place_market:
            place_books = bf.get_live_prices([place_market["marketId"]])
            if place_books:
                place_runners = extract_runner_data(place_market, place_books[0], race_label)
                suggestions += detect_each_way_value(
                    runners, place_runners, len(runners),
                    cfg["signals"]["each_way_value"],
                )

    if cfg["signals"]["market_outliers"]["enabled"]:
        outliers = detect_market_outliers(runners, prior, cfg["signals"]["market_outliers"])
        # Shadow mode = log only, don't alert
        for o in outliers:
            book_log.record_suggestion(o, mode="shadow")

    # Fire alerts
    for s in suggestions:
        tg.send_tip(s, cfg["bankroll"]["point_size_eur"], mode)
        book_log.record_suggestion(s, mode=mode)

    return suggestions


def should_process(market: dict, minutes_before: int) -> bool:
    """True if race is ~minutes_before from off."""
    start = datetime.fromisoformat(market["marketStartTime"].replace("Z", "+00:00"))
    now = datetime.utcnow().replace(tzinfo=start.tzinfo)
    delta = (start - now).total_seconds() / 60
    return (minutes_before - 1) <= delta <= (minutes_before + 1)


def should_snapshot_baseline(market: dict) -> bool:
    """True if race is ~45min away — take baseline prices for steam detection."""
    start = datetime.fromisoformat(market["marketStartTime"].replace("Z", "+00:00"))
    now = datetime.utcnow().replace(tzinfo=start.tzinfo)
    delta = (start - now).total_seconds() / 60
    return 44 <= delta <= 46


def main_loop():
    cfg = load_config()
    bf = BetfairClient()
    tg = TelegramNotifier()
    book_log = BetLog()

    tg.send_startup()
    log.info("Agent started")

    price_history = {}       # market_id -> {selection_id: best_back} at T-45
    races_today = set()
    last_summary = None
    last_no_bet_msg = None

    while True:
        try:
            cfg = load_config()  # re-read every cycle so config edits take effect
            mode = current_mode(cfg)
            today = date.today()

            # Reset daily state at midnight UTC
            if datetime.utcnow().hour == 0 and datetime.utcnow().minute < 5:
                price_history.clear()
                races_today.clear()

            # Settlement pass: grade yesterday's unresolved bets
            book_log.settle_pending(bf)

            # Weekly summary on Sunday evening
            if (datetime.utcnow().weekday() == 6
                    and datetime.utcnow().hour == 21
                    and last_summary != today
                    and cfg["alerts"]["send_summary_sunday_evening"]):
                stats = book_log.weekly_stats()
                tg.send_weekly_summary(stats)
                last_summary = today

            markets = bf.list_todays_uk_ire_races()
            eligible = [m for m in markets
                        if len(m["runners"]) >= cfg["coverage"]["min_runners"]]

            # Take baseline snapshots at T-45
            for m in eligible:
                if should_snapshot_baseline(m) and m["marketId"] not in price_history:
                    books = bf.get_live_prices([m["marketId"]])
                    if books:
                        snap = {}
                        for r in books[0].get("runners", []):
                            ex = r.get("ex", {})
                            if ex.get("availableToBack"):
                                snap[r["selectionId"]] = ex["availableToBack"][0]["price"]
                        price_history[m["marketId"]] = snap

            # Process races at T-20
            processed_this_cycle = 0
            suggestions_this_cycle = 0
            for m in eligible:
                if m["marketId"] in races_today:
                    continue
                if should_process(m, cfg["alerts"]["minutes_before_off"]):
                    s = process_race(bf, m, price_history, cfg, tg, book_log, mode)
                    races_today.add(m["marketId"])
                    processed_this_cycle += 1
                    suggestions_this_cycle += len(s)

            # End-of-card "nothing today" message
            now = datetime.utcnow()
            if (cfg["mode"]["daily_no_bet_message"]
                    and now.hour == 20 and now.minute < 5
                    and last_no_bet_msg != today):
                if book_log.count_today_suggestions() == 0:
                    tg.send_no_bets_today(len(eligible))
                last_no_bet_msg = today

            time.sleep(60)  # main loop cadence

        except Exception as e:
            log.exception("Loop iteration failed: %s", e)
            time.sleep(120)  # back off on error


if __name__ == "__main__":
    main_loop()
