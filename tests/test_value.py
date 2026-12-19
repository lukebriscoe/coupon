"""The value bet: a price you can take that beats the sharp market."""
from __future__ import annotations

import pytest

from football import selector, store
from tests.conftest import make_fixture

STAKE = 5.0


def priced(fid, home, away, skybet, pinnacle=None, betfair=None):
    """A fixture with Sky Bet plus optional sharp books, each (home, draw, away)."""
    fixture = make_fixture(fid, home, away, *skybet)

    def book(prices):
        return {home: prices[0], "Draw": prices[1], away: prices[2]}

    fixture.bookmaker_prices = {"skybet": book(skybet)}
    if pinnacle:
        fixture.bookmaker_prices["pinnacle"] = book(pinnacle)
    if betfair:
        fixture.bookmaker_prices["betfair_ex_uk"] = book(betfair)
    return fixture


def test_sky_bet_longer_than_the_sharp_line_is_value(config):
    # Pinnacle has the away side at ~3.05 fair; Sky Bet offers 3.60.
    card = [priced("v", "Home", "Away", (2.20, 3.30, 3.60),
                   pinnacle=(2.45, 3.40, 3.10))]
    bet = selector.build_value(card, config, STAKE)

    assert bet.is_available
    leg = bet.legs[0].selection
    assert (leg.label, leg.bookmaker, leg.odds) == ("Away", "skybet", 3.60)
    assert bet.expected_value > 0
    assert "edge" in bet.note


def test_fair_price_is_de_vigged_before_comparing(config):
    """Pinnacle's raw 3.10 overstates the margin-free price — the edge must be
    measured against fair, not against Pinnacle's quote."""
    card = [priced("v", "Home", "Away", (2.20, 3.30, 3.60),
                   pinnacle=(2.45, 3.40, 3.10))]
    fair, _ = selector.sharp_fair_probabilities(card[0], config["value"])
    assert sum(fair.values()) == pytest.approx(1.0)
    assert fair["Away"] < 1 / 3.10   # fair odds are longer than the quote


def test_sharp_books_are_averaged(config):
    card = [priced("v", "H", "A", (2.0, 3.4, 4.0),
                   pinnacle=(2.0, 3.5, 4.0), betfair=(2.1, 3.5, 3.9))]
    fair, books = selector.sharp_fair_probabilities(card[0], config["value"])
    assert books == ["pinnacle", "betfair_ex_uk"]
    pin, _ = selector.sharp_fair_probabilities(
        card[0], {**config["value"], "sharp_books": ["pinnacle"]})
    assert fair["H"] != pytest.approx(pin["H"])


def test_least_bad_price_is_backed_when_nothing_beats_the_line(config):
    # Sky Bet is shorter than Pinnacle everywhere — the normal case.
    card = [priced("n", "Home", "Away", (2.30, 3.20, 3.10),
                   pinnacle=(2.40, 3.40, 3.25))]
    bet = selector.build_value(card, config, STAKE)

    assert bet.is_available
    assert bet.expected_value < 0
    assert bet.note.startswith("Least bad")
    best = selector.value_candidates(card, config["value"])[0]
    assert bet.legs[0].selection.label == best.outcome


def test_thin_positive_edge_is_backed_but_flagged(config):
    # Pinnacle's away price de-vigs to ~3.55 fair; Sky Bet's 3.60 is +1.4%.
    card = [priced("t", "Home", "Away", (2.20, 3.30, 3.60),
                   pinnacle=(2.30, 3.40, 3.50))]
    best = selector.value_candidates(card, config["value"])[0]
    assert 0 < best.edge < config["value"]["min_edge"]

    bet = selector.build_value(card, config, STAKE)
    assert "under the 3%" in bet.note
    assert "Least bad" not in bet.note


def test_no_bet_without_a_sharp_line(mismatch_card, config):
    bet = selector.build_value(mismatch_card, config, STAKE)
    assert not bet.is_available
    assert "Pinnacle" in bet.unavailable_reason


def pinnacle_only(config):
    """Averaging the exchange into its own fair price mostly cancels its edge —
    as it should. Exchange value shows up when Pinnacle disagrees with it."""
    return {**config, "value": {**config["value"], "sharp_books": ["pinnacle"]}}


def test_exchange_price_is_cut_by_commission(config):
    """Betfair at 4.40 is 4.23 after 5% — that's what the maths must use."""
    card = [priced("x", "Home", "Away", (1.90, 3.40, 3.80),
                   pinnacle=(1.95, 3.60, 3.70),
                   betfair=(1.96, 3.65, 4.40))]
    bet = selector.build_value(card, pinnacle_only(config), STAKE)

    leg = bet.legs[0].selection
    assert leg.bookmaker == "betfair_ex_uk"
    assert leg.quoted_odds == 4.40
    assert leg.odds == pytest.approx(1 + 3.40 * 0.95, abs=0.01)
    assert bet.potential_return == pytest.approx(STAKE * leg.odds, abs=0.01)
    assert "commission" in bet.note


def test_illiquid_exchange_is_ignored(config):
    """A wide Betfair book is stale or thin — neither yardstick nor offer."""
    card = [priced("t", "Home", "Away", (2.20, 3.30, 3.40),
                   pinnacle=(2.30, 3.40, 3.30),
                   betfair=(1.80, 2.90, 4.00))]  # a 115% book
    bet = selector.build_value(card, config, STAKE)
    for leg in bet.legs:
        assert leg.selection.bookmaker != "betfair_ex_uk"
    _, books = selector.sharp_fair_probabilities(card[0], config["value"])
    assert books == ["pinnacle"]


def test_long_shots_are_capped(config):
    """A big edge at 15.0 is too noisy to trust over any sensible sample."""
    card = [priced("l", "Giant", "Minnow", (1.20, 7.00, 15.0),
                   pinnacle=(1.18, 7.50, 13.0))]
    bet = selector.build_value(card, config, STAKE)
    for leg in bet.legs:
        assert leg.selection.odds <= config["value"]["max_odds"]


def test_biggest_edge_wins_and_others_are_counted(config):
    card = [
        priced("a", "A", "B", (2.20, 3.30, 3.60), pinnacle=(2.45, 3.40, 3.10)),
        priced("c", "C", "D", (2.30, 3.40, 3.40), pinnacle=(2.40, 3.40, 3.20)),
    ]
    bet = selector.build_value(card, config, STAKE)
    assert bet.legs[0].selection.label == "B"
    assert "1 other price also clears" in bet.note


def test_value_bet_round_trips_through_the_ledger(config):
    card = [priced("x", "Home", "Away", (1.90, 3.40, 3.80),
                   pinnacle=(1.95, 3.60, 3.70), betfair=(1.96, 3.65, 4.40))]
    bet = selector.build_value(card, pinnacle_only(config), STAKE)

    restored = store._bet_from_dict(store._bet_to_dict(bet))
    leg = restored.legs[0].selection
    assert (leg.bookmaker, leg.quoted_odds, leg.odds) == (
        "betfair_ex_uk", 4.40, bet.legs[0].selection.odds)


def test_old_ledger_legs_default_to_sky_bet():
    leg = {"fixture_id": "f", "league_key": "k", "league_short": "PL",
           "home_team": "H", "away_team": "A",
           "kickoff": "2026-08-22T15:00:00+01:00", "market": "h2h",
           "label": "H", "odds": 2.0, "fair_probability": 0.5,
           "price_source": "skybet", "result": "won"}
    restored = store._leg_from_dict(leg)
    assert restored.selection.bookmaker == "skybet"
    assert restored.selection.quoted_odds is None
