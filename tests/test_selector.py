from __future__ import annotations

import pytest

from football import selector
from football.models import MARKET_DOUBLE_CHANCE

STAKE = 10.0


# ── Which Double Chance forms are backable ────────────────────────

def test_home_or_away_double_chance_is_excluded_by_default(mismatch_card, config):
    """"Forest or Leeds" wins on anything but a draw — a bet against one
    outcome rather than a pick, and unreadable on a coupon."""
    pool = selector.candidate_selections(mismatch_card, config)
    dc = [s for s in pool if s.market == MARKET_DOUBLE_CHANCE]

    assert dc, "team-or-draw selections should still be available"
    assert all(s.covers_draw for s in dc)


def test_home_or_away_can_be_re_enabled(mismatch_card, config):
    permissive = {**config, "double_chance": {"allow_home_or_away": True}}
    pool = selector.candidate_selections(mismatch_card, permissive)

    assert any(not s.covers_draw for s in pool)


def test_match_result_selections_are_never_filtered(mismatch_card, config):
    """The draw-coverage rule applies to Double Chance only."""
    pool = selector.candidate_selections(mismatch_card, config)
    labels = {s.label for s in pool if s.market != MARKET_DOUBLE_CHANCE}

    for fixture in mismatch_card:
        assert fixture.home_team in labels
        assert fixture.away_team in labels
        assert "Draw" in labels


def test_excluded_form_cannot_reach_any_bet(mismatch_card, config):
    slip = selector.build_slip(mismatch_card, config)
    for bet in slip.available_bets:
        for leg in bet.legs:
            assert leg.selection.covers_draw, \
                f"{bet.title} contains a home-or-away leg: {leg.selection.label}"


# ── Poisson binomial ──────────────────────────────────────────────

def test_probability_at_least_all_legs_is_the_product():
    probs = [0.6, 0.7, 0.8]
    assert selector.probability_at_least(probs, 3) == pytest.approx(0.6 * 0.7 * 0.8)


def test_probability_at_least_zero_is_certain():
    assert selector.probability_at_least([0.1, 0.2], 0) == 1.0


def test_probability_at_least_more_than_available_is_impossible():
    assert selector.probability_at_least([0.9, 0.9], 3) == 0.0


def test_probability_at_least_partial_matches_hand_calculation():
    # Exactly-two-or-more from three 50/50s = 4 of the 8 equally likely outcomes.
    assert selector.probability_at_least([0.5, 0.5, 0.5], 2) == pytest.approx(0.5)


def test_partial_success_is_far_likelier_than_a_clean_sweep():
    probs = [0.6] * 10
    assert selector.probability_at_least(probs, 7) > selector.probability_at_least(probs, 10) * 50


# ── Evens banker ──────────────────────────────────────────────────

def _banker(card, config):
    return selector.build_banker(
        selector.candidate_selections(card, config), config, STAKE)


def test_banker_is_the_likeliest_selection_at_evens_or_longer(mismatch_card, config):
    """Watford at 2.25 (42%) beats every other price of 2.00 or more."""
    bet = _banker(mismatch_card, config)

    assert bet.is_available
    assert bet.title == "Evens Banker"
    assert bet.legs[0].selection.label == "Watford"


def test_banker_never_pays_less_than_evens(mismatch_card, even_card, config):
    for card in (mismatch_card, even_card):
        bet = _banker(card, config)
        assert bet.legs[0].selection.odds >= 2.0


def test_banker_brute_force_matches(even_card, mismatch_card, config):
    for card in (even_card, mismatch_card):
        pool = [s for s in selector.candidate_selections(card, config)
                if s.market == "h2h" and s.odds >= 2.0]
        best = max(s.fair_probability for s in pool)
        bet = _banker(card, config)
        assert bet.legs[0].selection.fair_probability == pytest.approx(best)


def test_banker_ignores_estimated_double_chance_prices(config):
    """A derived Double Chance at 2.02 could be 1.95 on the real board."""
    from tests.conftest import make_fixture

    # "Away or Draw" is ~42% here at a derived 2.31 — it would win if allowed.
    card = [make_fixture("x", "Home", "Away", 1.65, 4.00, 5.50)]
    with_dc = {**config, "banker": {**config["banker"],
                                    "markets": ["h2h", "double_chance"]}}
    assert _banker(card, with_dc).legs[0].selection.market == "double_chance"

    bet = _banker(card, config)
    assert all(leg.selection.market == "h2h" for leg in bet.legs)


def test_banker_declines_when_evens_money_is_a_long_shot(config):
    from tests.conftest import make_fixture

    card = [make_fixture("x", "Big Club", "Minnow", 1.30, 5.50, 9.00)]
    bet = _banker(card, config)

    assert not bet.is_available
    assert "too long" in bet.unavailable_reason


def test_banker_on_an_empty_card(config):
    bet = selector.build_banker([], config, STAKE)
    assert not bet.is_available
    assert bet.unavailable_reason


# ── The 4/1+ underdog accumulator ─────────────────────────────────

def test_underdog_acca_backs_every_team_facing_a_big_outsider(mismatch_card, config):
    bet = selector.build_underdog_acca(mismatch_card, config, STAKE)

    assert bet.is_available
    assert [leg.selection.label for leg in bet.legs] == [
        "Derby County",        # Cardiff 5.75
        "Wolves",              # Preston 5.20
        "Southampton",         # Stoke 5.20
        "West Ham United",     # Charlton 7.00
    ]


def test_underdog_acca_uses_match_result_not_double_chance(mismatch_card, config):
    bet = selector.build_underdog_acca(mismatch_card, config, STAKE)
    assert all(leg.selection.market != MARKET_DOUBLE_CHANCE for leg in bet.legs)


def test_underdog_acca_combined_price(mismatch_card, config):
    bet = selector.build_underdog_acca(mismatch_card, config, STAKE)
    assert bet.combined_odds == pytest.approx(6.37, abs=0.01)
    assert bet.potential_return == pytest.approx(63.66, abs=0.05)


def test_underdog_acca_is_empty_when_no_outsider_qualifies(even_card, config):
    """A flat card: the longest underdog is 3.30, so nothing qualifies."""
    bet = selector.build_underdog_acca(even_card, config, STAKE)

    assert not bet.is_available
    assert "4/1" in bet.unavailable_reason


def test_underdog_acca_threshold_is_exclusive_below_four_to_one(config):
    from tests.conftest import make_fixture

    just_under = [make_fixture("x", "Home", "Away", 1.60, 3.80, 4.95)]
    just_over = [make_fixture("y", "Home", "Away", 1.60, 3.80, 5.00)]

    assert not selector.build_underdog_acca(just_under, config, STAKE).is_available
    assert selector.build_underdog_acca(just_over, config, STAKE).is_available


def test_worked_example_man_utd_versus_west_brom(config):
    """Man Utd 1/5 v West Brom 5/1 — West Brom clears 4/1, so back Man Utd."""
    from tests.conftest import make_fixture

    card = [make_fixture("e", "Manchester United", "West Brom", 1.20, 7.00, 6.00)]
    bet = selector.build_underdog_acca(card, config, STAKE)

    assert [leg.selection.label for leg in bet.legs] == ["Manchester United"]


def test_the_big_underdog_itself_is_never_backed(config):
    """The rule backs the team facing the outsider, not the outsider."""
    from tests.conftest import make_fixture

    card = [make_fixture("e", "Manchester United", "West Brom", 1.20, 7.00, 6.00)]
    bet = selector.build_underdog_acca(card, config, STAKE)

    assert "West Brom" not in [leg.selection.label for leg in bet.legs]


def test_a_match_where_both_sides_clear_the_bar_is_skipped(config):
    """Regression: a draw-dominated market qualified both teams, putting two
    mutually exclusive results in one accumulator — a bet that cannot win."""
    from tests.conftest import make_fixture

    card = [make_fixture("d", "Home", "Away", 5.20, 1.45, 5.60)]
    bet = selector.build_underdog_acca(card, config, STAKE)

    assert not bet.is_available
    assert bet.legs == []


def test_a_skipped_match_is_explained_not_dropped_silently(config):
    from tests.conftest import make_fixture

    card = [
        make_fixture("d", "Drawy Home", "Drawy Away", 5.20, 1.45, 5.60),
        make_fixture("n", "Strong", "Weak", 1.30, 5.50, 6.00),
    ]
    bet = selector.build_underdog_acca(card, config, STAKE)

    assert [leg.selection.label for leg in bet.legs] == ["Strong"]
    assert "Drawy Home v Drawy Away" in bet.note
    assert "cannot win" in bet.note


def test_no_accumulator_ever_holds_both_sides_of_a_match(config):
    from tests.conftest import make_fixture

    card = [
        make_fixture("a", "A Home", "A Away", 5.20, 1.45, 5.60),
        make_fixture("b", "B Home", "B Away", 6.00, 1.40, 5.10),
        make_fixture("c", "C Home", "C Away", 1.30, 5.50, 6.00),
    ]
    bet = selector.build_underdog_acca(card, config, STAKE)

    fixture_ids = [leg.selection.fixture_id for leg in bet.legs]
    assert len(fixture_ids) == len(set(fixture_ids))


def test_large_underdog_acca_gets_a_system_bet_alternative(config):
    from tests.conftest import make_fixture

    card = [
        make_fixture(f"big{i}", f"Home {i}", f"Away {i}", 1.50, 4.00, 6.00)
        for i in range(8)
    ]
    bet = selector.build_underdog_acca(card, config, STAKE)

    assert len(bet.legs) == 8
    assert bet.note is not None
    assert "any 5 from 8" in bet.note
    # The honest point of the note: partial success is vastly likelier.
    assert bet.joint_probability < 0.10


def test_small_underdog_acca_has_no_system_bet_note(mismatch_card, config):
    bet = selector.build_underdog_acca(mismatch_card, config, STAKE)
    assert bet.note is None


# ── Whole slip ────────────────────────────────────────────────────

def test_slip_has_banker_value_and_acca(mismatch_card, config):
    slip = selector.build_slip(mismatch_card, config)
    assert [b.kind for b in slip.bets] == ["evens_banker", "value", "underdog_acca"]


def test_each_bet_carries_its_own_stake(mismatch_card, config):
    slip = selector.build_slip(mismatch_card, config)
    stakes = {b.kind: b.stake for b in slip.bets}
    assert stakes == {"evens_banker": 10.0, "value": 5.0, "underdog_acca": 5.0}


def test_a_day_costs_twenty_pounds(mismatch_card, config):
    """£10 + £5 + £5 — guard against drift."""
    slip = selector.build_slip(mismatch_card, config)
    assert slip.stake == pytest.approx(20.0)


def test_every_kick_off_is_in_scope(config):
    """No 3pm filter: a 12:30 mismatch reaches the acca, a 17:30 game the banker."""
    from datetime import datetime
    from tests.conftest import make_fixture, UK

    lunch = make_fixture("lunch", "Liverpool", "Forest", 1.44, 4.75, 6.00)
    tea = make_fixture("tea", "Leeds", "Brentford", 2.05, 3.50, 3.70)
    for f, (h, m) in ((lunch, (12, 30)), (tea, (17, 30))):
        f.kickoff = datetime(2026, 8, 29, h, m, tzinfo=UK)
        for s in f.selections:
            s.kickoff = f.kickoff

    slip = selector.build_slip([lunch, tea], config)
    bets = {b.kind: b for b in slip.bets}
    assert [l.selection.label for l in bets["underdog_acca"].legs] == ["Liverpool"]
    assert bets["evens_banker"].legs[0].selection.label == "Leeds"


def test_bookmaker_only_bets_show_negative_expected_value(mismatch_card, config):
    """Without a sharp line there's no value bet, and the margin makes every
    Sky Bet price a loser on average."""
    slip = selector.build_slip(mismatch_card, config)
    for bet in slip.available_bets:
        assert bet.expected_value < 0, f"{bet.title} claims a positive edge"


def test_slip_survives_an_empty_card(config):
    slip = selector.build_slip([], config)
    assert slip.available_bets == []
    assert all(b.unavailable_reason for b in slip.bets)


def test_potential_return_is_stake_times_price(mismatch_card, config):
    slip = selector.build_slip(mismatch_card, config)
    for bet in slip.available_bets:
        assert bet.potential_return == pytest.approx(
            bet.stake * bet.combined_odds, abs=0.01)
