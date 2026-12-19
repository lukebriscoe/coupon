# Coupon

Coupon reads the Sky Bet prices for the UK weekend football card and recommends
three bets for each of Saturday and Sunday.

| Bet | Stake | What it is |
|---|---|---|
| **Evens Banker** | £10 | The most likely match result priced at evens (2.00) or longer |
| **Value Bet** | £5 | The price that most beats the sharp market (Pinnacle and Betfair Exchange), on Sky Bet or the exchange |
| **Opponents 4/1+ Acca** | £5 | Every team whose opponent is priced at 4/1 or longer, in one accumulator |

**£20 a day, £40 a weekend.** Both days run the same rules over every kick-off
on the day. All stakes and thresholds are in `config.yaml`.

The value bet is the only one that can show positive expected value. The
other two are priced by Sky Bet alone, so its margin makes them losers on
average. When nothing beats the sharp line, the closest price is still backed
and labelled "least bad", so the ledger records every weekend rather than only
the good ones.

Nothing here places a bet. It's all just for fun, and every bet shows its
true probability and expected value next to the potential return.

## Setup

Requires Python 3.9+.

```bash
cd ~/Projects/coupon
python3 -m venv venv
./venv/bin/pip install -r requirements.txt

cp .env.example .env      # then add your key
./venv/bin/python app.py  # http://127.0.0.1:5057
```

### The API key

Sky Bet has no public API and every odds aggregator blocks scraping, so prices come
from [The Odds API](https://the-odds-api.com), which carries Sky Bet under the
`skybet` bookmaker key. The free tier is 500 credits a month.

Without a key the app runs in **demo mode** against `data/demo_card.json` — real
fixtures for 22 August 2026, but the prices are market composites and invented
placeholders, labelled as such throughout the UI.

Everything tunable lives in `config.yaml` — thresholds, odds floors, leagues, stake,
de-vig method.

## How it works

1. **Fetch**: one request per league (`soccer_epl`, `soccer_efl_champ`,
   `soccer_england_league1`, `soccer_england_league2`) for Sky Bet, Pinnacle and
   the Betfair Exchange. The API bills per ten bookmakers, so the two sharp books
   cost nothing extra. One request returns the whole weekend.
2. **De-vig**: Sky Bet's three prices imply more than 100%; that excess is their
   margin. It's removed so probabilities are comparable across fixtures that are
   juiced by different amounts. Proportional by default, Shin available in config.
3. **Select**: the banker and acca use Sky Bet's de-vigged prices. The value bet
   de-vigs Pinnacle and Betfair separately and averages them into a fair price,
   then compares that with Sky Bet and with the Betfair back price after 5%
   commission. A thin exchange book (over 104%) is ignored, as is anything
   longer than 8.0, where an edge is too noisy to separate from luck.

The card shows every Saturday kick-off with the 15:00 games marked.

## Published site

Live at **[lukebriscoe.com/coupon/](https://lukebriscoe.com/coupon/)**.

`.github/workflows/publish.yml` rebuilds daily: weekday mornings to keep next
Saturday's prices fresh, three attempts on Saturday morning for the definitive
card, and an evening settle each of Saturday and Sunday. Sunday mirrors Saturday:
morning builds to record the banker before the lock, then a night settle. It can
also be triggered by hand.

Three morning attempts because GitHub queues scheduled workflows and can start
them hours late — on 29 August 2026 the 08:30 build did not begin until 13:55.
The real protection is the ledger lock: past 10:00 UK on match day a recorded
slip is frozen, so a late build refreshes the page but cannot rewrite the bets
you placed. `ledger.lock_after_hour` sets the cut-off.

Settlement waits until the evening because the scores feed lags: at 16:55 the
15:00 games still reported `completed: false` with live scores showing.

Odds move all week, so a page built on Sunday is badly out of date by Friday while
still looking current. The daily rebuild keeps it within a day, and the page also
carries its own build time and warns in the browser if what you're reading is more
than 24 hours old.

Build it locally with:

```bash
./venv/bin/python freeze.py --output _site --prefix /coupon
```

The site lives under a path prefix, so pages are rendered against a `base_url`
carrying it — Werkzeug puts that in `SCRIPT_NAME` and every `url_for` comes out
correctly prefixed. Setting `SCRIPT_NAME` via `environ_base` *looks* equivalent
but is silently ignored, because the test client binds its URL adapter from
`base_url`. Anything needing a live server (the refresh link, the settle button)
is hidden in static builds.

`data/slips.json` is committed by the workflow so history and performance survive
between runs. That ledger is public, as is everything else on the site.

## Layout

```
app.py               Flask routes
freeze.py            renders the site to static HTML for Pages
config.yaml          every threshold
football/
  odds_client.py     The Odds API — caching, credit tracking, kick-off filters
  devig.py           margin removal, Double Chance derivation
  selector.py        the banker, acca and value bet builders
  models.py          Fixture, Selection, Bet, Slip
  store.py           slip logging and P&L
  settle.py          results and settlement
.github/workflows/
  publish.yml        daily build, Sunday settle, deployed to Pages
  tests.yml          pytest and a static-build smoke test
```

## Tracking

Slips generated from live odds are logged to `data/slips.json`. After the results
are in, hit **Settle logged bets** — `/scores` is fetched (2 credits per league),
each leg resolved, and P&L updated. `/performance` breaks the record down by bet
type, which is the only way to find out whether any of them actually pays.
Slips from before December 2026 hold the retired bets (the 1.50 banker, double
and treble), which keep their own rows.

Demo runs are not logged; there'd be nothing real to measure.

## Tests

```bash
./venv/bin/python -m pytest tests/ -q
```

The ones that matter most: de-vigged probabilities always sum to 1; the banker
is checked against brute force and never pays under evens; the value bet uses
the price after commission and is labelled least bad when its edge is negative;
the 15:00 filter is pinned on both sides of the BST/GMT boundary; and one losing
leg always sinks an accumulator.
