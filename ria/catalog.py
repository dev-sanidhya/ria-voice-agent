"""Structured package catalog and the ONLY place prices are computed.

Every rupee figure Ria can put in a payment link comes from `quote()`. The model never
types an amount into a payment link; it gets a quote_id and the server fills the numbers.
Figures are transcribed from data/package_details.md, data/price_guide.md and
data/flight_fares_15dec.md (treated as today's live prices). `tests/test_catalog.py`
checks that quote() reproduces every total in price_guide.md.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import asdict, dataclass, field

GST = 0.05
TCS = 0.02
GROUP_DEPOSIT_PER_PERSON = 100_000
TRIP_PROTECTION_PER_PERSON = 3_000

# Customised Paris And Swiss flight add-ons, per adult, from flight_fares_15dec.md
FLIGHTS = {
    "smart_value": {
        "per_adult": 91_610,
        "label": "Air France nonstop Mumbai-Paris (15 May, 04:40-11:05) + Etihad 1-stop via Abu Dhabi back from Zurich (22 May)",
    },
    "nonstop_both_ways": {
        "per_adult": 128_251,
        "label": "Air France nonstop Mumbai-Paris + SWISS nonstop Zurich-Mumbai",
    },
}


@dataclass
class Package:
    key: str
    name: str
    kind: str  # "group" | "customised"
    nights: int
    cities: str
    card: str  # one-line summary for the in-prompt fact sheet
    details: str  # compact detail card returned by get_package_details
    # group: per-adult price (with group airfare from Mumbai) per departure date (ISO)
    dates: dict = field(default_factory=dict)
    joining_direct_per_adult: int | None = None  # group, land only (own flights)
    # customised: per-adult land price, any date
    land_per_adult: int | None = None
    flight_options: tuple = ()
    special: str = ""


PACKAGES: dict[str, Package] = {}


def _add(p: Package) -> None:
    PACKAGES[p.key] = p


_add(
    Package(
        key="paris_and_swiss",
        name="Paris And Swiss",
        kind="customised",
        nights=6,
        cities="2N Paris, 4N Central/Southern Switzerland (Interlaken region)",
        land_per_adult=203_432,
        flight_options=("smart_value", "nonstop_both_ways"),
        card=(
            "Paris And Swiss (customised, private pace, 6N: 2N Paris + 4N Swiss): Rs 2,03,432/adult land only, any date. "
            "Includes Eiffel 2nd floor priority access + Seine cruise + city tour, TGV Paris-Switzerland, 4-day Swiss Pass, "
            "Jungfraujoch AND Titlis, breakfasts, insurance up to 60. Excludes flights, visa, lunch/dinner, USD 10/person/day tips."
        ),
        details=(
            "PARIS AND SWISS - customised, self-paced, no tour manager, 6N/7D (2N Paris, 4N Central/Southern Switzerland). Rating 4/5 (1.2k).\n"
            "Day 1 Paris: private airport transfer. Day 2: Paris city tour + 1-hr Seine cruise + Eiffel Tower 2nd floor with priority (skip-the-line) access. "
            "Day 3: TGV train Paris to Switzerland, make own way to hotel. Day 4: Mt Titlis (3,020 m, Rotair, glacier, Cliff Walk). "
            "Day 5: Jungfraujoch 'Top of Europe' via Interlaken/Grindelwald cogwheel train. Day 6: free (Lucerne etc. free on Swiss Pass). Day 7: train to Zurich airport.\n"
            "Hotels (or similar): Paris - Opera Lafayette / Color Design / Londres et New York / Champerret Elysees. "
            "Switzerland - Ibis Styles Bern City / Hotel Jardin / La Pergola / Sorell Ador. A 'Value' hotel grade exists (e.g. Novotel Paris Centre Tour Eiffel, "
            "Hotel Eden Spiez, Beau Rivage Weggis) but its price needs the expert.\n"
            "Includes: 6 breakfasts, transfers/trains above, 4-day Swiss Pass, insurance (travellers up to 60 only). "
            "Excludes: international flights, visa, lunch/dinner, mandatory tips USD 10/person/day, city taxes at hotel, Louvre, Versailles, Eiffel summit.\n"
            "Flights can be added: smart value (Air France nonstop out 15 May 04:40-11:05 + Etihad 1-stop back via Abu Dhabi) Rs 91,610/adult; "
            "nonstop both ways (Air France + SWISS) Rs 1,28,251/adult. Live fares, confirmed at ticketing.\n"
            "Changes such as a 3rd Paris night, Interlaken-specific hotel or a double bed are possible but priced by the expert on a callback.\n"
            "May 2027 dates are not open online yet; departures are daily. Payment: 10% of land cost now (plus full airfare if flights added), "
            "rest 21 days before. Booking deposit is non-refundable; within 21 days 100% cancellation."
        ),
    )
)

_add(
    Package(
        key="europe_for_all",
        name="Europe for All - Summer 2027",
        kind="group",
        nights=7,
        cities="1N Amsterdam, 1N Brussels, 2N Paris, 3N Zurich",
        dates={"2027-05-04": 228_601, "2027-05-09": 223_601, "2027-05-12": 218_601, "2027-05-16": 218_601,
               "2027-05-19": 218_601, "2027-05-23": 218_601, "2027-05-30": 218_601},
        joining_direct_per_adult=156_601,
        card=(
            "Europe for All (group tour, most booked, 7N: Amsterdam 1, Brussels 1, Paris 2, Zurich 3): Rs 2,18,601/adult with flights from Mumbai "
            "(12 or 16 May; 14% off). Flights, visa, tour manager, Indian dinners, tips included. Eiffel 2nd level, Seine cruise, Titlis, Lucerne. "
            "Jungfraujoch is an optional extra. Hotels near airports. Joining direct (own flights) Rs 1,56,601/adult."
        ),
        details=(
            "EUROPE FOR ALL - Summer 2027, group tour with Thomas Cook tour manager, 7N/8D. Rating 4.2 (1.4k). 'Most booked'.\n"
            "Day 1 Amsterdam. Day 2 Madurodam (from 10 May) + cheese & clog farm + Amsterdam orientation, drive to Brussels. "
            "Day 3 Brussels Grand Place + Atomium photo stop, drive to Paris. Day 4 Paris guided tour + Eiffel 2nd level + Seine cruise. "
            "Day 5 drive Paris to Zurich (600 km). Day 6 free OR optional Jungfraujoch + Interlaken (extra, paid in euro cash to tour manager). "
            "Day 7 Mt Titlis + Lucerne. Day 8 fly home from Zurich.\n"
            "Hotels (or similar): Ibis Styles Amsterdam Airport, Best Western Wavre / ibis Brussels Airport, Ibis Styles Paris Roissy-CDG / Ace Marne La Vallee, "
            "B&B Oftringen / Ibis Zurich Messe Airport. Mostly outside city centres.\n"
            "Includes: return economy group airfare from Mumbai, Schengen visa, medical insurance, AC coach, entrances, tour manager (min 15-20 guests), "
            "7 breakfasts + 7 Indian (Jain/veg/non-veg) dinners, all tips. No lunches.\n"
            "Mumbai departures in May 2027 (per adult): 4 May Rs 2,28,601; 9 May Rs 2,23,601; 12, 16, 19, 23, 30 May Rs 2,18,601. "
            "Joining direct (own flights) Rs 1,56,601/adult. Booking: Rs 1,00,000 + Rs 3,000 trip protection per person now, 50% 60 days before, rest 30 days before."
        ),
    )
)

_add(
    Package(
        key="swiss_french_delight",
        name="Swiss French Delight - Summer 2027",
        kind="group",
        nights=7,
        cities="3N Paris, 3N Dottingen, 1N Zurich",
        dates={"2027-05-04": 261_001, "2027-05-11": 261_001, "2027-05-18": 261_001, "2027-05-25": 261_001},
        card=(
            "Swiss French Delight (group tour, 7N: Paris 3, Switzerland 4): Rs 2,61,001/adult with flights (Tue 11 or 18 May; 12% off). "
            "Most sightseeing of any option: Eiffel 3rd level (summit), Versailles, Disneyland 1 day, illumination tour, Titlis, Lucerne lake cruise, "
            "chocolate factory, Gstaad, Bern. Jungfraujoch optional extra. Visa, tour manager, 5 Indian lunches + 7 dinners included."
        ),
        details=(
            "SWISS FRENCH DELIGHT - Summer 2027, group tour, 7N/8D (3N Paris, 3N Dottingen, 1N Zurich). Rating 4.2 (2.7k). 'Most booked'.\n"
            "Day 2 Paris guided tour + Versailles + Seine cruise + Eiffel 3rd level (weather permitting) + illumination tour. Day 3 Disneyland Paris (1 park). "
            "Day 4 drive to Switzerland via Three Country Bridge. Day 5 free OR optional Jungfraujoch + Interlaken (extra, euro cash). "
            "Day 6 Maison Cailler chocolate factory, Gstaad, Bern. Day 7 Lucerne, lake cruise, Mt Titlis. Day 8 fly home.\n"
            "Hotels (or similar): Paris - Moxy CDG / Holiday Inn / Ace Marne La Vallee; Hotel La Maison Suisse Dottingen; Zurich - Holiday Inn Express Airport.\n"
            "Includes: group airfare from Mumbai, Schengen visa, medical insurance, tour manager, 7 breakfasts, 5 Indian lunches + 2 packed, 7 Indian dinners, tips.\n"
            "Mumbai departures May 2027: Tue 4, 11, 18, 25 May, Rs 2,61,001/adult. Booking: Rs 1,00,000 + Rs 3,000 per person now."
        ),
    )
)

_add(
    Package(
        key="european_dhamaka",
        name="European Dhamaka - Summer 2027",
        kind="group",
        nights=6,
        cities="2N Paris, 2N Oftringen, 1N Frankfurt, 1N Amsterdam",
        dates={"2027-05-09": 199_391, "2027-05-23": 199_391, "2027-05-30": 199_391},
        card=(
            "European Dhamaka (budget group tour, 6N: Paris 2, Switzerland 2, Frankfurt 1, Amsterdam 1): Rs 1,99,391/adult with flights "
            "(Sun 9 or 23 May; 15% off). Eiffel 2nd level, Seine, Titlis, Lucerne, Rhine Falls, Black Forest, Cologne, Amsterdam canal cruise. "
            "No Interlaken/Jungfraujoch. 6 Indian dinners, no lunches."
        ),
        details=(
            "EUROPEAN DHAMAKA - Summer 2027, budget group tour, 6N/7D (2N Paris, 2N Oftringen, 1N Frankfurt, 1N Amsterdam). Rating 4.2 (1.5k).\n"
            "Paris guided tour + Eiffel 2nd level + Seine cruise; Mt Titlis + Lucerne; Rhine Falls + Black Forest; Cologne Cathedral; Amsterdam canal cruise.\n"
            "No Interlaken or Jungfraujoch, no Versailles/Disneyland. Hotels near airports (Ibis Styles Roissy-CDG, B&B Oftringen, Holiday Inn Express Frankfurt Airport).\n"
            "Includes flights from Mumbai, visa, insurance, tour manager, 6 breakfasts + 6 Indian dinners, tips. No lunches.\n"
            "Mumbai departures May 2027: Sun 9, 23, 30 May, Rs 1,99,391/adult."
        ),
    )
)

_add(
    Package(
        key="swiss_french_magic_riviera",
        name="Swiss French Magic With French Riviera - Summer 2027",
        kind="group",
        nights=10,
        cities="3N Antibes, 3N Paris, 2N Geneva, 2N Zurich",
        dates={"2027-05-01": 333_618, "2027-05-23": 328_618},
        card=(
            "Swiss French Magic with French Riviera (premium group, 10N: Riviera 3, Paris 3, Geneva 2, Zurich 2): Rs 3,28,618/adult (23 May). "
            "Nice, Monaco, Cannes, Versailles, Eiffel summit, Disneyland, Glacier 3000, Jungfraujoch with lunch included, all meals Indian."
        ),
        details=(
            "SWISS FRENCH MAGIC WITH FRENCH RIVIERA - premium group, 10N/11D (3N Antibes, 3N Paris, 2N Geneva, 2N Zurich).\n"
            "Nice, Monaco, Eze, Cannes, St Tropez ferry, Marseille; Paris tour, Seine, Versailles, Eiffel 3rd level, illumination, Disneyland; "
            "Geneva, Glacier 3000, Gstaad, Golden Pass train, Chaplin museum, chocolate factory, Lucerne, Jungfraujoch + Interlaken included. No Titlis.\n"
            "Breakfast, lunch and dinner (Indian). Mumbai departures: 1 May Rs 3,33,618; 23 May Rs 3,28,618 per adult."
        ),
    )
)

_add(
    Package(
        key="magical_europe",
        name="Magical Europe - Summer 2027",
        kind="group",
        nights=10,
        cities="3N London, 3N Paris, 2N Geneva, 2N Zurich",
        dates={"2027-05-02": 399_026, "2027-05-09": 399_026, "2027-05-16": 399_026, "2027-05-23": 399_026},
        card="Magical Europe (premium group, 10N incl. 3N London): Rs 3,99,026/adult (2/9/16/23 May). UK + Schengen visa, Jungfraujoch included.",
        details=(
            "MAGICAL EUROPE - premium group, 10N/11D (3N London, 3N Paris, 2N Geneva, 2N Zurich). London (Tussauds, London Eye, Harry Potter Studio), "
            "Paris with Versailles, Eiffel summit, Disneyland; Glacier 3000, Golden Pass, Jungfraujoch + Interlaken. UK + Schengen visa. "
            "Mumbai departures 2, 9, 16, 23 May: Rs 3,99,026/adult."
        ),
    )
)

_add(
    Package(
        key="aneru_gujarati",
        name="Aneru Europe - Gujarati Special",
        kind="group",
        nights=8,
        cities="3N Paris, 2N Geneva, 2N Engelberg, 1N Zurich",
        dates={"2027-05-07": 337_718, "2027-05-18": 337_718, "2027-05-21": 337_718},
        special="Jain/vegetarian meals only, community group",
        card="Aneru Europe Gujarati Special (group, 8N, Jain/veg only): Rs 3,37,718/adult (7/18/21 May). Jungfraujoch AND Titlis included.",
        details=(
            "ANERU EUROPE - GUJARATI SPECIAL, group 8N/9D (3N Paris, 2N Geneva/Leysin, 2N Engelberg, 1N Zurich). Jain/vegetarian meals only. "
            "Versailles, Eiffel summit, Disneyland (5 hrs), Glacier 3000, Golden Pass, Jungfraujoch + Interlaken, Mt Titlis. "
            "Mumbai departures 7, 18, 21 May: Rs 3,37,718/adult."
        ),
    )
)

_add(
    Package(
        key="london_paris_swiss",
        name="London Paris And Swiss",
        kind="customised",
        nights=8,
        cities="2N London, 2N Paris, 4N Central/Southern Switzerland",
        land_per_adult=284_974,
        card="London Paris And Swiss (customised, 8N): Rs 2,84,974/adult land only (flights, visa extra).",
        details=(
            "LONDON PARIS AND SWISS - customised, 8N/9D (2N London, 2N Paris, 4N Switzerland). Land only Rs 2,84,974/adult; flights and UK+Schengen visa extra. "
            "Eiffel 2nd floor, Titlis, Jungfraujoch on Swiss Pass. Breakfast only. Flight add-on priced by the expert."
        ),
    )
)

_add(
    Package(
        key="swiss_paris_private",
        name="Swiss With Paris - Private Journey",
        kind="customised",
        nights=7,
        cities="3N Central/Southern Switzerland, 1N Zurich, 3N Paris",
        land_per_adult=451_829,
        card="Swiss With Paris Private Journey (customised, private car and guide, 7N): Rs 4,51,829/adult land only.",
        details=(
            "SWISS WITH PARIS - PRIVATE JOURNEY, customised private (car at disposal 10 hrs on sightseeing days), 7N/8D (3N Swiss, 1N Zurich, 3N Paris). "
            "Land only Rs 4,51,829/adult; flights and visa extra. Versailles, Disneyland, Jungfraujoch, Titlis. Breakfast only. Flight add-on priced by the expert."
        ),
    )
)


def find_package(name_or_key: str) -> Package | None:
    """Resolve a package by key or (fuzzy) name, case-insensitive."""
    if not name_or_key:
        return None
    s = name_or_key.strip().lower()
    if s in PACKAGES:
        return PACKAGES[s]
    norm = lambda x: "".join(ch for ch in x.lower() if ch.isalnum())  # noqa: E731
    ns = norm(s)
    for p in PACKAGES.values():
        if ns == norm(p.name) or ns == norm(p.key):
            return p
    for p in PACKAGES.values():
        pn = norm(p.name.split(" - ")[0])
        if pn and (pn in ns or ns in pn):
            return p
    return None


class QuoteError(ValueError):
    pass


@dataclass
class Quote:
    quote_id: str
    package_key: str
    package_name: str
    option: str
    departure_date: str
    travellers: str
    adults: int
    total_trip_inr: int  # GST-inclusive, as in price_guide.md
    amount_now_inr: int  # what the payment link charges today
    tcs_inr: int  # 2% TCS collected on top at payment, refundable via ITR
    per_adult_inr: int
    payment_terms: str
    caveats: list
    bookable: bool = True

    def public(self) -> dict:
        return asdict(self)


_QUOTES: dict[str, Quote] = {}


def _parse_date(s: str) -> dt.date:
    try:
        return dt.date.fromisoformat(s.strip())
    except Exception as e:  # noqa: BLE001
        raise QuoteError(f"departure_date must be YYYY-MM-DD, got {s!r}") from e


def quote(package: str, option: str = "", adults: int = 2, children: int = 0, departure_date: str = "") -> Quote:
    p = find_package(package)
    if p is None:
        raise QuoteError(f"unknown package {package!r}; valid: {', '.join(PACKAGES)}")
    try:
        adults = int(adults)
        children = int(children or 0)
    except (TypeError, ValueError) as e:
        raise QuoteError("adults/children must be whole numbers") from e
    if adults < 1 or adults > 9:
        raise QuoteError("adults must be between 1 and 9")
    caveats: list[str] = []
    bookable = True
    if children:
        bookable = False
        caveats.append("Child prices are not in our system: a holiday expert must quote children. Offer a callback.")
    if adults % 2 == 1:
        bookable = False
        caveats.append("Prices are per adult on twin sharing; an odd number of adults needs a single/triple room quote from the expert.")

    option = (option or "").strip().lower().replace(" ", "_").replace("-", "_")
    # accept the natural names a model reaches for
    aliases_customised = {"with_flights": "smart_value", "flights": "smart_value", "smart": "smart_value",
                          "smart_flights": "smart_value", "nonstop": "nonstop_both_ways", "direct": "nonstop_both_ways",
                          "direct_flights": "nonstop_both_ways", "land": "land_only", "joining_direct": "land_only"}
    aliases_group = {"flights": "with_flights", "with_flight": "with_flights", "land_only": "joining_direct",
                     "own_flights": "joining_direct", "smart_value": "with_flights"}
    option = (aliases_customised if p.kind == "customised" else aliases_group).get(option, option)
    d = _parse_date(departure_date) if departure_date else None

    if p.kind == "group":
        if option in ("", "with_flights", "group", "mumbai"):
            option = "with_flights"
            if d is None:
                raise QuoteError(f"group tour needs a departure_date; Mumbai departures: {', '.join(p.dates)}")
            iso = d.isoformat()
            if iso not in p.dates:
                raise QuoteError(f"no departure on {iso}; Mumbai departures: {', '.join(p.dates)}")
            per_adult = p.dates[iso]
        elif option == "joining_direct":
            if p.joining_direct_per_adult is None:
                raise QuoteError("joining direct price not available for this package")
            if d is None or d.isoformat() not in p.dates:
                raise QuoteError(f"pick a tour date: {', '.join(p.dates)}")
            iso = d.isoformat()
            per_adult = p.joining_direct_per_adult
            caveats.append("Joining direct means booking your own flights to Amsterdam and back from Zurich.")
        else:
            raise QuoteError("option for group tours: with_flights or joining_direct")
        tour_cost = per_adult * adults
        total = round(tour_cost * (1 + GST))
        now = (GROUP_DEPOSIT_PER_PERSON + TRIP_PROTECTION_PER_PERSON) * adults
        terms = ("Rs 1,00,000 + Rs 3,000 trip protection per person now; 50% of tour cost 60 days before departure; "
                 "balance 30 days before. Deposit follows the cancellation table.")
    else:
        if d is None:
            raise QuoteError("customised package needs a departure_date (any date)")
        iso = d.isoformat()
        land = p.land_per_adult * adults
        land_total = round(land * (1 + GST))
        deposit = round(land * 0.10)
        if option in ("", "land_only"):
            option = "land_only"
            total, now, per_adult = land_total, deposit, p.land_per_adult
            caveats.append("Land only: international flights and Schengen visa are not included.")
        elif option in p.flight_options:
            f = FLIGHTS[option]["per_adult"] * adults
            total = land_total + f
            now = f + deposit
            per_adult = p.land_per_adult + FLIGHTS[option]["per_adult"]
            caveats.append(f"Flights: {FLIGHTS[option]['label']}. Live fare, confirmed when ticketed. Visa not included.")
        else:
            valid = ["land_only", *p.flight_options]
            raise QuoteError(f"option for {p.name}: {', '.join(valid)}")
        if d.month >= 4:
            caveats.append("April-June 2027 dates are not open online yet; today's price is held and the expert confirms hotels at booking.")
        terms = ("10% of land cost now (plus full airfare if flights are included); balance 21 days before departure. "
                 "Booking deposit is non-refundable; within 21 days the full cost applies.")
    tcs = round(total * TCS)
    trav = f"{adults} adult{'s' if adults != 1 else ''}" + (f", {children} child{'ren' if children != 1 else ''}" if children else "")
    qid = "Q" + hashlib.sha1(json.dumps([p.key, option, adults, children, iso]).encode()).hexdigest()[:6].upper()
    q = Quote(
        quote_id=qid,
        package_key=p.key,
        package_name=p.name,
        option=option,
        departure_date=iso,
        travellers=trav,
        adults=adults,
        total_trip_inr=int(total),
        amount_now_inr=int(now),
        tcs_inr=int(tcs),
        per_adult_inr=int(per_adult),
        payment_terms=terms,
        caveats=caveats,
        bookable=bookable,
    )
    _QUOTES[qid] = q
    return q


def get_quote(qid: str) -> Quote | None:
    return _QUOTES.get((qid or "").strip().upper())


def allowed_amounts(adults: int = 2) -> set[int]:
    """Rupee figures Ria may legitimately say on a call for `adults` travellers (used by the live compliance monitor
    and the judge). Kept tight on purpose: a loose set lets invented numbers through by coincidence. Figures from
    quotes actually given in the call (incl. TCS) are added by the caller of this function."""
    vals: set[int] = set()
    for p in PACKAGES.values():
        vals.update(p.dates.values())
        for v in (p.joining_direct_per_adult, p.land_per_adult):
            if v:
                vals.add(v)
        opts = (["with_flights", "joining_direct"] if p.kind == "group" else ["land_only", *p.flight_options])
        dates = list(p.dates) if p.kind == "group" else ["2027-05-15"]
        for o in opts:
            for d in dates:
                try:
                    q = quote(p.key, o, adults, 0, d)
                except QuoteError:
                    continue
                vals.update({q.total_trip_inr, q.amount_now_inr, q.per_adult_inr})
    for f in FLIGHTS.values():
        vals.update({f["per_adult"], f["per_adult"] * adults})
    vals.update({
        100_000, 103_000, 3_000, 15_000, 12_000,  # deposit, trip protection, HDFC offers
        56_299, 57_619, 70_632, 31_633, 33_991, 47_406, 62_000, 35_000, 70_000,  # fares, group airfare, early bird
        49_687, 29_281,  # builder activity prices from the lead
        253_601, 296_001, 234_391, 191_601, 223_614,  # strike-through "was" prices
    })
    return vals
