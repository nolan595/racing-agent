"""
Signal detection. Each function takes market data and returns zero or more
bet suggestions with edge estimates. Pure functions — easy to test and extend.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Optional


SignalType = Literal["steam", "each_way", "double", "outlier"]


@dataclass
class BetSuggestion:
    signal: SignalType
    race: str                 # "14:30 Newmarket"
    horse: str                # "Stellar Dream"
    price: float              # decimal odds
    edge_pct: float           # estimated % edge vs fair price
    stake_points: float
    bet_type: str             # "WIN", "EACH_WAY", "DOUBLE"
    rationale: str            # short human-readable explanation
    extra: dict = None        # e.g. {"partner_horse": "...", "partner_race": "..."}


# ---------------------------------------------------------------
# Fair price estimation
# ---------------------------------------------------------------
def implied_prob(decimal_odds: float) -> float:
    return 1.0 / decimal_odds if decimal_odds > 0 else 0.0


def normalise_book(runners: list[dict]) -> dict[str, float]:
    """
    Strip the overround to get each runner's fair win probability as
    implied by the current Betfair market. Best back prices, normalised.
    """
    raw = {}
    for r in runners:
        back = r.get("best_back")
        if back and back > 1.0:
            raw[r["selection_id"]] = implied_prob(back)
    total = sum(raw.values())
    if total == 0:
        return {}
    return {sid: p / total for sid, p in raw.items()}


# ---------------------------------------------------------------
# Signal 1: Steam movers
# ---------------------------------------------------------------
def detect_steam_movers(
    current_runners: list[dict],
    prices_30min_ago: dict[str, float],
    config: dict,
) -> list[BetSuggestion]:
    suggestions = []
    min_drop = config["min_price_drop_pct"] / 100
    min_vol = config["min_volume_eur"]
    min_edge = config["min_edge_pct"] / 100

    fair_probs = normalise_book(current_runners)

    for r in current_runners:
        sid = r["selection_id"]
        current = r.get("best_back")
        prior = prices_30min_ago.get(sid)
        volume = r.get("traded_volume", 0)

        if not (current and prior and current > 1.0 and prior > 1.0):
            continue
        if volume < min_vol:
            continue

        # Price drop means shorter odds = implied prob went up
        prob_lift = implied_prob(current) - implied_prob(prior)
        relative_drop = (prior - current) / prior

        if relative_drop < min_drop:
            continue

        # Our fair estimate: current market prob + half the move
        # (smart money is directionally right but market tends to over-react)
        fair_prob = fair_probs.get(sid, implied_prob(current))
        fair_prob_adjusted = fair_prob + (prob_lift * 0.3)
        fair_price = 1.0 / fair_prob_adjusted if fair_prob_adjusted > 0 else 999
        edge = (current - fair_price) / fair_price

        if edge >= min_edge:
            suggestions.append(BetSuggestion(
                signal="steam",
                race=r["race_label"],
                horse=r["name"],
                price=current,
                edge_pct=edge * 100,
                stake_points=config["stake_points"],
                bet_type="WIN",
                rationale=f"Shortened {relative_drop*100:.1f}% in last 30min "
                          f"on €{volume:,.0f} traded",
            ))
    return suggestions


# ---------------------------------------------------------------
# Signal 2: Each-way value
# ---------------------------------------------------------------
def detect_each_way_value(
    win_runners: list[dict],
    place_runners: list[dict],
    num_runners: int,
    config: dict,
) -> list[BetSuggestion]:
    """
    Traditional EW terms with a bookmaker are typically 1/4 or 1/5 odds
    on top 3 (8+ runner handicap) or top 4 (16+ runner handicap).
    We compare this theoretical EW payout to Betfair's actual Place market —
    when the Place market is generous relative to theoretical EW terms, the
    EW bet has positive expected value on its place leg alone.
    """
    if num_runners < config["min_place_runners"]:
        return []

    # Match terms: UK standard EW for handicaps
    if num_runners >= 16:
        places_paid, fraction = 4, 0.25
    elif num_runners >= 8:
        places_paid, fraction = 3, 0.25
    else:
        places_paid, fraction = 3, 0.20

    place_by_id = {p["selection_id"]: p for p in place_runners}
    min_edge = config["min_edge_pct"] / 100
    suggestions = []

    for w in win_runners:
        sid = w["selection_id"]
        p = place_by_id.get(sid)
        win_back = w.get("best_back")
        place_back = p.get("best_back") if p else None
        if not (win_back and place_back and win_back > 2.0):
            continue

        # Theoretical EW place-leg price if betting EW at the win odds:
        # you receive (win_price - 1) * fraction + 1 on place leg
        theoretical_place_price = (win_back - 1) * fraction + 1
        # Betfair's actual place market price is what the market thinks the
        # true place probability is worth. If it's higher than theoretical,
        # the EW place-leg has positive EV.
        edge = (place_back - theoretical_place_price) / theoretical_place_price

        if edge >= min_edge:
            suggestions.append(BetSuggestion(
                signal="each_way",
                race=w["race_label"],
                horse=w["name"],
                price=win_back,
                edge_pct=edge * 100,
                stake_points=config["stake_points"],
                bet_type="EACH_WAY",
                rationale=f"Place market @ {place_back:.2f} beats theoretical "
                          f"EW place price {theoretical_place_price:.2f} "
                          f"(1/{int(1/fraction)} odds, top {places_paid})",
                extra={"places_paid": places_paid, "ew_fraction": fraction},
            ))
    return suggestions


# ---------------------------------------------------------------
# Signal 3: Doubles
# ---------------------------------------------------------------
def find_double_combinations(
    single_suggestions: list[BetSuggestion],
    config: dict,
) -> list[BetSuggestion]:
    """
    Combine two independent value selections into a double.
    Joint price = p1 * p2, joint edge must clear threshold.
    Independence enforced by requiring different meetings.
    """
    min_joint_edge = config["min_joint_edge_pct"] / 100
    require_diff = config["require_different_meetings"]
    doubles = []

    # Only use win-singles with meaningful edge as double legs
    candidates = [s for s in single_suggestions
                  if s.bet_type == "WIN" and s.edge_pct >= 3]

    for i, a in enumerate(candidates):
        for b in candidates[i+1:]:
            if require_diff:
                a_meet = a.race.split()[-1]
                b_meet = b.race.split()[-1]
                if a_meet == b_meet:
                    continue

            # Fair prices (from each leg's estimated edge)
            fair_a = a.price / (1 + a.edge_pct / 100)
            fair_b = b.price / (1 + b.edge_pct / 100)
            joint_price = a.price * b.price
            joint_fair = fair_a * fair_b
            joint_edge = (joint_price - joint_fair) / joint_fair

            if joint_edge >= min_joint_edge:
                doubles.append(BetSuggestion(
                    signal="double",
                    race=f"{a.race} + {b.race}",
                    horse=f"{a.horse} / {b.horse}",
                    price=joint_price,
                    edge_pct=joint_edge * 100,
                    stake_points=config["stake_points"],
                    bet_type="DOUBLE",
                    rationale=f"Two independent value picks, joint price "
                              f"{joint_price:.2f}",
                    extra={
                        "leg_a": {"horse": a.horse, "race": a.race, "price": a.price},
                        "leg_b": {"horse": b.horse, "race": b.race, "price": b.price},
                    },
                ))

    doubles.sort(key=lambda d: d.edge_pct, reverse=True)
    return doubles[:config["max_legs_per_day"]]


# ---------------------------------------------------------------
# Signal 4: Market outliers (shadow mode)
# ---------------------------------------------------------------
def detect_market_outliers(
    current_runners: list[dict],
    prices_30min_ago: dict[str, float],
    config: dict,
) -> list[BetSuggestion]:
    """
    Horse drifting while top-3 rivals shorten: possibly overlooked.
    Logged in shadow mode — we learn whether these actually hit.
    """
    suggestions = []
    min_edge = config["min_edge_pct"] / 100

    # Identify horses that shortened materially in the top of the market
    shortening_top = 0
    for r in current_runners[:5]:  # top 5 in the market
        sid = r["selection_id"]
        current = r.get("best_back")
        prior = prices_30min_ago.get(sid)
        if current and prior and current < prior * 0.95:
            shortening_top += 1

    if shortening_top < 2:
        return []  # need broad market movement to call it

    for r in current_runners:
        sid = r["selection_id"]
        current = r.get("best_back")
        prior = prices_30min_ago.get(sid)
        if not (current and prior and current > prior * 1.10):
            continue  # only interested in drifters >10%

        # Rough fair: assume true prob is closer to prior price
        fair_price = prior
        edge = (current - fair_price) / fair_price

        if edge >= min_edge:
            suggestions.append(BetSuggestion(
                signal="outlier",
                race=r["race_label"],
                horse=r["name"],
                price=current,
                edge_pct=edge * 100,
                stake_points=0,  # shadow = no stake
                bet_type="WIN",
                rationale=f"Drifted {(current/prior - 1)*100:.1f}% while "
                          f"{shortening_top} rivals shortened (shadow)",
            ))
    return suggestions
