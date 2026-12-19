"""The bet builders: an evens banker, the 4/1+ acca and a value bet.

Everything here works on de-vigged probabilities, so selections are comparable
across fixtures regardless of how heavily each match is juiced.

Two rules apply to every accumulator:
  * One leg per fixture. Two selections from the same match are correlated, and
    Sky Bet won't let you combine them anyway.
  * Nothing is presented as a certainty. Every bet reports its true joint
    probability and expected value alongside the potential return.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import comb

from football import devig
from football.models import (
    MARKET_DOUBLE_CHANCE,
    MARKET_H2H,
    SOURCE_EXCHANGE,
    SOURCE_SKYBET,
    Bet,
    BetLeg,
    Fixture,
    Selection,
    Slip,
)


# ── Probability helpers ───────────────────────────────────────────

def probability_at_least(probabilities: list[float], k: int) -> float:
    """Chance that at least k of these independent selections win.

    A Poisson binomial, computed by dynamic programming over the exact
    distribution of the number of winners.
    """
    if k <= 0:
        return 1.0
    if k > len(probabilities):
        return 0.0

    # distribution[i] = probability that exactly i legs have won so far.
    distribution = [1.0]
    for p in probabilities:
        nxt = [0.0] * (len(distribution) + 1)
        for wins, prob in enumerate(distribution):
            nxt[wins] += prob * (1.0 - p)
            nxt[wins + 1] += prob * p
        distribution = nxt
    return sum(distribution[k:])


# ── Candidate pool ────────────────────────────────────────────────

def candidate_selections(fixtures: list[Fixture], config: dict) -> list[Selection]:
    """Every backable selection across the card, in the configured markets.

    The "Home or Away" form of Double Chance is dropped unless explicitly
    enabled — it wins on anything but a draw, which is a bet against one
    outcome rather than a pick, and it reads as gibberish on a coupon.
    """
    eligible = set(config["eligible_markets"])
    allow_home_or_away = config.get("double_chance", {}).get(
        "allow_home_or_away", False)

    return [
        selection
        for fixture in fixtures
        for selection in fixture.selections
        if selection.market in eligible
        and (selection.covers_draw
             or selection.market != MARKET_DOUBLE_CHANCE
             or allow_home_or_away)
    ]


def _legs(selections: list[Selection]) -> list[BetLeg]:
    return [BetLeg(selection=s) for s in selections]


# ── Evens banker ──────────────────────────────────────────────────

def build_banker(pool: list[Selection], config: dict, stake: float) -> Bet:
    """The most likely selection on the day priced at evens or longer.

    The old banker chased odds-on shots at 1.50 and returned about a fiver on
    a tenner. This one insists on doubling the stake, then takes whatever is
    most likely to land at that price.
    """
    cfg = config["banker"]
    min_odds = cfg["min_odds"]
    min_probability = cfg.get("min_probability", 0.0)
    markets = set(cfg.get("markets", config["eligible_markets"]))
    title = ("Evens Banker" if min_odds == 2.0
             else f"{_fractional_threshold(min_odds)}+ Banker")

    in_market = [s for s in pool if s.market in markets]
    priced = [s for s in in_market if s.odds >= min_odds]
    best = max(priced, key=lambda s: s.fair_probability, default=None)

    if best is None or best.fair_probability < min_probability:
        if not in_market:
            reason = "No fixtures with prices."
        elif best is None:
            reason = (f"Nothing on the card is priced at "
                      f"{_fractional_threshold(min_odds)} or longer.")
        else:
            reason = (
                f"The likeliest selection at {_fractional_threshold(min_odds)} or "
                f"longer is {best.label} at {best.fair_probability:.0%} — too long "
                "a shot to call a banker."
            )
        return Bet(kind="evens_banker", title=title, legs=[], stake=stake,
                   unavailable_reason=reason)

    return Bet(kind="evens_banker", title=title, legs=_legs([best]), stake=stake)


# ── 4/1+ acca ─────────────────────────────────────────────────────

def build_underdog_acca(fixtures: list[Fixture], config: dict, stake: float) -> Bet:
    """Back every team whose opponent is priced at 4/1 or longer.

    Implemented literally as specified. On a full card this can qualify a
    dozen teams, and a twelve-leg accumulator of 60% shots lands roughly twice
    in a thousand attempts — so when the leg count gets silly, a system-bet
    alternative is attached rather than the selections being quietly trimmed.
    """
    cfg = config["underdog_acca"]
    threshold = cfg["opponent_min_odds"]

    picks: list[Selection] = []
    skipped: list[str] = []

    for fixture in fixtures:
        qualifying = [
            team for team in (fixture.home_team, fixture.away_team)
            if (fixture.price_for(fixture.opponent_of(team)) or 0.0) >= threshold
        ]

        # Both sides can clear the bar only in a draw-dominated market, where
        # each team is an outsider to the draw. There is no strong side to back
        # there, and taking both would put two mutually exclusive results in one
        # accumulator — a bet that cannot win.
        if len(qualifying) != 1:
            if qualifying:
                skipped.append(fixture.label)
            continue

        match = next(
            (s for s in fixture.selections
             if s.market != MARKET_DOUBLE_CHANCE and s.label == qualifying[0]),
            None,
        )
        if match is not None:
            picks.append(match)

    title = f"Opponents {_fractional_threshold(threshold)}+ Acca"

    if not picks:
        return Bet(
            kind="underdog_acca", title=title, legs=[], stake=stake,
            unavailable_reason=(
                f"No fixture today has an underdog priced at "
                f"{_fractional_threshold(threshold)} or longer, so this bet has "
                "nothing to include."
            ),
        )

    bet = Bet(kind="underdog_acca", title=title, legs=_legs(picks), stake=stake)

    notes: list[str] = []

    if skipped:
        notes.append(
            f"Skipped {', '.join(skipped)}: both sides are priced over "
            f"{_fractional_threshold(threshold)}, so there is no strong team to "
            "back and taking both would be a bet that cannot win."
        )

    if len(picks) >= cfg["system_bet_threshold"]:
        total = len(picks)
        needed = max(2, int(total * cfg["system_bet_ratio"]))
        probabilities = [s.fair_probability for s in picks]
        all_win = bet.joint_probability
        partial = probability_at_least(probabilities, needed)
        notes.append(
            f"All {total} legs landing is a {all_win:.2%} shot — this is a "
            f"lottery ticket, not a strategy. The same {total} selections as an "
            f"“any {needed} from {total}” system bet ({comb(total, needed):,} lines) "
            f"pays out {partial:.1%} of the time, which keeps the idea intact at "
            "a realistic hit rate."
        )

    bet.note = " ".join(notes) if notes else None
    return bet


# ── Value bet ─────────────────────────────────────────────────────

@dataclass
class ValueCandidate:
    """One outcome at the best price you can take for it, against fair."""

    fixture: Fixture
    outcome: str
    bookmaker: str
    quoted_odds: float      # as shown by the bookmaker or exchange
    odds: float             # after exchange commission — what you really get
    fair_probability: float
    sharp_books: list[str]

    @property
    def edge(self) -> float:
        """Expected return per pound staked, above break-even. 0.05 is 5%."""
        return self.fair_probability * self.odds - 1.0

    @property
    def fair_odds(self) -> float:
        return 1.0 / self.fair_probability


def _three_way(fixture: Fixture, prices: dict[str, float] | None) -> bool:
    keys = (fixture.home_team, fixture.away_team, fixture.draw_key)
    return bool(prices) and all(prices.get(k, 0) > 1.0 for k in keys)


def _liquid(book: str, prices: dict[str, float], cfg: dict) -> bool:
    """Exchange books only count when the spread is tight enough to trust."""
    if book not in cfg.get("exchanges", []):
        return True
    return devig.overround(prices) <= cfg["max_exchange_overround"]


def sharp_fair_probabilities(fixture: Fixture, cfg: dict,
                             method: str = "proportional"
                             ) -> tuple[dict[str, float], list[str]]:
    """The fair chance of each result, averaged across the sharp books.

    Each book is de-vigged on its own first, so a wider margin on one can't
    drag the average. Returns ({}, []) when no sharp book priced the match.
    """
    fair: list[dict[str, float]] = []
    used: list[str] = []
    for book in cfg["sharp_books"]:
        prices = fixture.bookmaker_prices.get(book)
        if not _three_way(fixture, prices) or not _liquid(book, prices, cfg):
            continue
        fair.append(devig.fair_probabilities(prices, method))
        used.append(book)

    if not fair:
        return {}, []
    outcomes = fair[0].keys()
    return {k: sum(f[k] for f in fair) / len(fair) for k in outcomes}, used


def value_candidates(fixtures: list[Fixture], cfg: dict,
                     method: str = "proportional") -> list[ValueCandidate]:
    """Every result at its best takeable price, with its edge against fair."""
    commission = cfg.get("exchange_commission", 0.0)
    exchanges = set(cfg.get("exchanges", []))
    candidates: list[ValueCandidate] = []

    for fixture in fixtures:
        fair, books = sharp_fair_probabilities(fixture, cfg, method)
        if not fair:
            continue

        for outcome, probability in fair.items():
            best: ValueCandidate | None = None
            for book in cfg["place_with"]:
                prices = fixture.bookmaker_prices.get(book)
                quoted = (prices or {}).get(outcome)
                if not quoted or quoted > cfg["max_odds"]:
                    continue
                if not _liquid(book, prices, cfg):
                    continue
                net = (1.0 + (quoted - 1.0) * (1.0 - commission)
                       if book in exchanges else quoted)
                if best is None or net > best.odds:
                    best = ValueCandidate(fixture, outcome, book, quoted,
                                          round(net, 2), probability, books)
            if best is not None:
                candidates.append(best)

    return sorted(candidates, key=lambda c: c.edge, reverse=True)


def _book_names(books: list[str]) -> str:
    from football.models import BOOKMAKER_NAMES
    return " and ".join(BOOKMAKER_NAMES.get(b, b) for b in books)


def _where(c: ValueCandidate) -> str:
    from football.models import BOOKMAKER_NAMES
    where = f"{c.quoted_odds:.2f} on {BOOKMAKER_NAMES.get(c.bookmaker, c.bookmaker)}"
    if c.odds != c.quoted_odds:
        where += f" ({c.odds:.2f} after commission)"
    return where


def build_value(fixtures: list[Fixture], config: dict, stake: float) -> Bet:
    """The price on the day that most beats the sharp market.

    Bookmakers like Sky Bet price for a recreational crowd and move slowly;
    Pinnacle and the Betfair Exchange move on informed money. Where Sky Bet (or
    the exchange itself, after commission) offers longer than the sharp line,
    the bet is positive expected value. It still loses most of the time —
    the edge only shows across many weekends, which is what the ledger is for.

    A bet is always made when there is a sharp line to compare with. When no
    price beats it, the closest one is backed and labelled "least bad", so the
    record isn't flattered by only counting the good days.
    """
    cfg = config["value"]
    min_edge = cfg["min_edge"]
    method = config.get("devig", {}).get("method", "proportional")
    title = "Value Bet"

    candidates = value_candidates(fixtures, cfg, method)
    if not candidates:
        return Bet(
            kind="value", title=title, legs=[], stake=stake,
            unavailable_reason=(
                f"Neither {_book_names(cfg['sharp_books'])} has a usable price "
                "on today's games, so there is no fair line to measure "
                "against."
            ),
        )

    best = candidates[0]

    fixture = best.fixture
    selection = Selection(
        fixture_id=fixture.id,
        league_key=fixture.league_key,
        league_short=fixture.league_short,
        home_team=fixture.home_team,
        away_team=fixture.away_team,
        kickoff=fixture.kickoff,
        market=MARKET_H2H,
        label=best.outcome,
        odds=best.odds,
        fair_probability=best.fair_probability,
        price_source=(SOURCE_EXCHANGE if best.bookmaker in cfg.get("exchanges", [])
                      else SOURCE_SKYBET),
        bookmaker=best.bookmaker,
        quoted_odds=best.quoted_odds if best.quoted_odds != best.odds else None,
    )

    notes = []
    if selection.quoted_odds is not None:
        notes.append(
            f"Back at {best.quoted_odds:.2f} on the Betfair Exchange; "
            f"{best.odds:.2f} is that price after "
            f"{cfg.get('exchange_commission', 0):.0%} commission, and the "
            "figures below use it."
        )
    fair = (f"Fair price {best.fair_odds:.2f}, from "
            f"{_book_names(best.sharp_books)} with the margin removed")
    if best.edge < 0:
        notes.insert(0, (
            f"Least bad: nothing beats the sharp line today. {fair}, so this is "
            f"a {best.edge:+.1%} edge — the smallest loss on the card, shown so "
            "the ledger builds a fair record of how the value bet performs."))
    elif best.edge < min_edge:
        notes.append(f"{fair}: a {best.edge:.1%} edge, under the {min_edge:.0%} "
                     "that would make it a confident call.")
    else:
        notes.append(f"{fair}: a {best.edge:.1%} edge.")
    others = sum(1 for c in candidates[1:] if c.edge >= min_edge)
    if others:
        notes.append(
            f"{others} other price{'s' if others != 1 else ''} also clear"
            f"{'s' if others == 1 else ''} {min_edge:.0%} today; this is the "
            "biggest.")

    return Bet(kind="value", title=title, legs=_legs([selection]),
               stake=stake, note=" ".join(notes))


# ── Slip assembly ─────────────────────────────────────────────────

def _fractional_threshold(decimal_odds: float) -> str:
    from football.models import to_fractional
    return to_fractional(decimal_odds)


def build_slip(fixtures: list[Fixture], config: dict,
               slip_date: str | None = None) -> Slip:
    """The day's three bets. Saturday and Sunday run the same rules.

    Every kick-off on the day is in scope for all three. The 3pm restriction
    made the banker pick from the flattest games on the card, because the
    broadcasters lift the mismatches into the 12:30 and 17:30 slots.
    """
    default_stake = config["stake"]
    pool = candidate_selections(fixtures, config)

    def stake_for(section: str) -> float:
        return config.get(section, {}).get("stake", default_stake)

    bets = [
        # The two singles share a row; the acca takes the full width below.
        build_banker(pool, config, stake_for("banker")),
        build_value(fixtures, config, stake_for("value")),
        build_underdog_acca(fixtures, config, stake_for("underdog_acca")),
    ]

    if slip_date is None:
        slip_date = (
            fixtures[0].kickoff.date().isoformat() if fixtures
            else datetime.now(timezone.utc).date().isoformat()
        )

    return Slip(
        date=slip_date,
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        fixtures=fixtures,
        bets=bets,
        stake=sum(b.stake for b in bets),
        all_fixtures=fixtures,
    )
