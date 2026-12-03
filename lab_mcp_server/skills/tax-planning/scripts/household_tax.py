"""Estimate a household's 2026 US federal tax return, compare filing statuses, and price ways to pay less.

Usage: household_tax.py <household.csv> [--bonus PERSON=AMOUNT]

The CSV has one row per person: a single filer, or a married couple. Its columns are
person,wages,pretax_401k,interest,qualified_dividends,long_term_gains,state_local_tax,mortgage_interest,charity,children
wages is gross pay before 401(k) deferrals. state_local_tax is state and local income (or sales) tax plus
property tax paid. charity is cash gifts. children is the number of qualifying children under 17 the person
would claim if filing separately. Missing columns count as 0.

A couple is compared filing jointly and filing separately. Every suggestion is priced by working the
return out again with the change made.

--bonus PERSON=AMOUNT also prices a bonus for that person both ways: taken as cash, or deferred into their
traditional 401(k) (up to the room left under the limit). It reports the cash the household keeps each way.
The difference is what deferring really costs, and the cash kept is what could go to a loan instead.

Federal only: state income tax is not included. Prints JSON.
"""

import argparse
import csv
import json
import math
import sys

COLUMNS = (
    "wages", "pretax_401k", "interest", "qualified_dividends", "long_term_gains",
    "state_local_tax", "mortgage_interest", "charity", "children",
)
RATES = (0.10, 0.12, 0.22, 0.24, 0.32, 0.35, 0.37)
BRACKET_TOPS = {
    "single": (12_400, 50_400, 105_700, 201_775, 256_225, 640_600),
    "married_joint": (24_800, 100_800, 211_400, 403_550, 512_450, 768_700),
    "married_separate": (12_400, 50_400, 105_700, 201_775, 256_225, 384_350),
    "head_of_household": (17_700, 67_450, 105_700, 201_750, 256_200, 640_600),
}
STANDARD_DEDUCTION = {"single": 16_100, "married_joint": 32_200, "married_separate": 16_100, "head_of_household": 24_150}
# Long-term gains and qualified dividends: taxable income up to the first figure is taxed at 0%, up to the second at 15%.
GAINS_TOPS = {
    "single": (49_450, 545_500),
    "married_joint": (98_900, 613_700),
    "married_separate": (49_450, 306_850),
    "head_of_household": (66_200, 579_600),
}
# Not indexed for inflation: Net Investment Income Tax, Additional Medicare Tax, and the child tax credit phase-out.
HIGH_INCOME = {"single": 200_000, "married_joint": 250_000, "married_separate": 125_000, "head_of_household": 200_000}
CTC_PHASE_OUT = {"single": 200_000, "married_joint": 400_000, "married_separate": 200_000, "head_of_household": 200_000}
CTC, CTC_REFUNDABLE = 2_200, 1_700
SALT_CAP, SALT_FLOOR, SALT_PHASE_DOWN = 40_400, 10_000, 505_000  # Halved when married filing separately.
NON_ITEMIZER_CHARITY = 1_000  # 2,000 when filing jointly.
SOCIAL_SECURITY_WAGE_BASE = 184_500
LIMIT_401K = 24_500


def number(row, column):
    value = (row.get(column) or "").strip().replace(",", "").lstrip("$")
    amount = float(value) if value else 0.0
    if amount < 0:
        raise ValueError(f"{row.get('person')}: {column} can't be negative.")
    return amount


def load(path):
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    people = [{"person": (row.get("person") or "").strip(), **{c: number(row, c) for c in COLUMNS}} for row in rows]
    if not 1 <= len(people) <= 2:
        raise ValueError("The CSV needs one row for a single filer, or two for a married couple.")
    for p in people:
        if p["pretax_401k"] > min(p["wages"], LIMIT_401K + 11_250):
            raise ValueError(f"{p['person']}: pretax_401k is more than the wages or the 401(k) limit allows.")
    return people


def bracket_tax(taxable, status):
    tax, bottom = 0.0, 0.0
    for top, rate in zip((*BRACKET_TOPS[status], math.inf), RATES):
        tax += max(0.0, min(taxable, top) - bottom) * rate
        if taxable < top:
            return tax, rate, top - taxable
        bottom = top
    return tax, RATES[-1], math.inf


def tax_return(people, status, itemize=None):
    """One federal return for `people`. itemize=None takes the bigger deduction; True or False forces it."""
    total = {c: sum(p[c] for p in people) for c in COLUMNS}
    separate = status == "married_separate"
    wages = total["wages"] - total["pretax_401k"]
    investment = total["interest"] + total["qualified_dividends"] + total["long_term_gains"]
    agi = wages + investment

    scale = 0.5 if separate else 1.0
    salt_cap = max(SALT_FLOOR * scale, SALT_CAP * scale - 0.3 * max(0.0, agi - SALT_PHASE_DOWN * scale))
    salt = min(total["state_local_tax"], salt_cap)
    # From 2026, itemized charitable gifts only count above 0.5% of AGI.
    itemized = salt + total["mortgage_interest"] + max(0.0, total["charity"] - 0.005 * agi)
    # From 2026, people who don't itemize can still deduct some cash gifts.
    standard = STANDARD_DEDUCTION[status] + min(total["charity"], NON_ITEMIZER_CHARITY * (2 if status == "married_joint" else 1))
    itemizing = itemized > standard if itemize is None else itemize
    deduction = itemized if itemizing else standard
    taxable = max(0.0, agi - deduction)

    preferential = min(taxable, total["qualified_dividends"] + total["long_term_gains"])
    ordinary = taxable - preferential
    ordinary_tax, bracket_rate, room = bracket_tax(ordinary, status)
    zero_top, fifteen_top = GAINS_TOPS[status]
    at_zero = min(preferential, max(0.0, zero_top - ordinary))
    at_fifteen = min(preferential - at_zero, max(0.0, fifteen_top - max(ordinary, zero_top)))
    gains_tax = at_fifteen * 0.15 + (preferential - at_zero - at_fifteen) * 0.20

    niit = 0.038 * min(investment, max(0.0, agi - HIGH_INCOME[status]))
    children = int(total["children"])
    phase_out = 50 * math.ceil(max(0.0, agi - CTC_PHASE_OUT[status]) / 1000)
    credit = max(0.0, CTC * children - phase_out)
    tax_before_credits = ordinary_tax + gains_tax
    nonrefundable = min(credit, tax_before_credits)
    refundable = min(credit - nonrefundable, CTC_REFUNDABLE * children, 0.15 * max(0.0, wages - 2_500))
    income_tax = tax_before_credits - nonrefundable - refundable

    fica = sum(min(p["wages"], SOCIAL_SECURITY_WAGE_BASE) * 0.062 + p["wages"] * 0.0145 for p in people)
    fica += max(0.0, total["wages"] - HIGH_INCOME[status]) * 0.009  # Additional Medicare Tax.
    return {
        "status": status,
        "people": [p["person"] for p in people],
        "adjusted_gross_income": agi,
        "deduction": {"used": "itemized" if itemizing else "standard", "amount": deduction,
                      "itemized": itemized, "standard": standard, "salt_counted": salt},
        "taxable_income": taxable,
        "ordinary_income_tax": ordinary_tax,
        "capital_gains_tax": gains_tax,
        "child_tax_credit": nonrefundable + refundable,
        "child_tax_credit_lost_to_phase_out": min(CTC * children, phase_out),
        "income_tax": income_tax,
        "net_investment_income_tax": niit,
        "fica": fica,
        "total_federal_tax": income_tax + niit + fica,
        "bracket_rate": bracket_rate,
        "room_in_bracket": room,
        "zero_rate_gains_room": max(0.0, zero_top - taxable),
    }


def file_separately(people):
    """Married filing separately: if one spouse itemizes, the other must too, so try both ways."""
    options = [[tax_return([p], "married_separate", itemize) for p in people] for itemize in (False, True)]
    return min(options, key=lambda returns: sum(r["total_federal_tax"] for r in returns))


def options_for(people):
    """Every way this household can file, cheapest first. Each option is a list of returns."""
    if len(people) == 2:
        options = [[tax_return(people, "married_joint")], file_separately(people)]
    else:
        options = [[tax_return(people, "head_of_household" if people[0]["children"] else "single")]]
    return sorted(options, key=total)


def total(returns):
    return sum(r["total_federal_tax"] for r in returns)


def best_total(people):
    return total(options_for(people)[0])


def changed(people, name, **changes):
    return [{**p, **changes} if p["person"] == name else p for p in people]


def suggestions(people, options):
    found, best = [], options[0]
    current = total(best)
    if len(options) > 1:
        gap = total(options[1]) - current
        found.append(
            f"File {'jointly' if best[0]['status'] == 'married_joint' else 'separately'}: it costs ${gap:,.0f} "
            "less than the other way. Filing separately also gives up some credits and deductions this script "
            "doesn't model, such as education credits and the student loan interest deduction."
        )
    for p in people:
        room = min(LIMIT_401K, p["wages"]) - p["pretax_401k"]
        if room >= 500:
            saving = current - best_total(changed(people, p["person"], pretax_401k=p["pretax_401k"] + room))
            found.append(
                f"{p['person']} can still defer ${room:,.0f} into a traditional 401(k) this year (up to the "
                f"${LIMIT_401K:,} limit). That would cut federal tax by about ${saving:,.0f}, so it costs about "
                f"${room - saving:,.0f} of take-home pay. Check the workplace plan for an employer match too."
            )
    for r in best:
        if r["zero_rate_gains_room"] >= 1_000:
            found.append(
                f"{' and '.join(r['people'])} could realize about ${r['zero_rate_gains_room']:,.0f} of long-term "
                "capital gains at a 0% federal rate this year (tax-gain harvesting), then rebuy to reset the cost "
                "basis. Each $1 of gains also raises AGI, so check credits that phase out."
            )
        deduction = r["deduction"]
        if deduction["used"] == "standard" and deduction["itemized"] > 0.75 * deduction["standard"]:
            charity = sum(p["charity"] for p in people if p["person"] in r["people"])
            if charity:
                bunched = best_total([{**p, "charity": p["charity"] * 2} for p in people])
                skipped = best_total([{**p, "charity": 0} for p in people])
                saving = 2 * current - bunched - skipped
                if saving >= 100:
                    found.append(
                        f"Itemized deductions (${deduction['itemized']:,.0f}) are close to the standard deduction. "
                        f"Giving two years of donations (${charity * 2:,.0f}) this year and none next year, for "
                        f"example through a donor-advised fund, would save about ${saving:,.0f} over the two years."
                    )
        if r["child_tax_credit_lost_to_phase_out"] > 0:
            found.append(
                f"${r['child_tax_credit_lost_to_phase_out']:,.0f} of the child tax credit is lost to the income "
                "phase-out. Every $1,000 of traditional 401(k) contributions wins back $50 of it."
            )
        if r["net_investment_income_tax"] > 0:
            found.append(
                f"${r['net_investment_income_tax']:,.0f} of Net Investment Income Tax (3.8%) applies because AGI is "
                f"over ${HIGH_INCOME[r['status']]:,}. Pre-tax 401(k) contributions lower AGI, and investments held "
                "in retirement accounts don't count."
            )
    return found


def price_bonus(people, name, amount):
    """The bonus as cash, against the bonus deferred into a traditional 401(k), on the household's best return."""
    person = next((p for p in people if p["person"].lower() == name.lower()), None)
    if person is None:
        raise ValueError(f"--bonus names {name!r}, who isn't in the CSV.")
    if amount <= 0:
        raise ValueError("--bonus needs a positive amount.")
    wages = person["wages"] + amount
    deferred = max(0.0, min(amount, min(LIMIT_401K, wages) - person["pretax_401k"]))
    base = best_total(people)
    as_cash = best_total(changed(people, person["person"], wages=wages)) - base
    into_401k = best_total(changed(people, person["person"], wages=wages, pretax_401k=person["pretax_401k"] + deferred)) - base
    cash_kept = amount - as_cash
    cash_kept_deferring = amount - deferred - into_401k
    return {
        "person": person["person"],
        "bonus": money(amount),
        "as_cash": {
            "extra_federal_tax_and_fica": money(as_cash),
            "cash_kept": money(cash_kept),
            "tax_rate_on_bonus_pct": round(as_cash / amount * 100, 1),
        },
        "into_401k": {
            "deferred": money(deferred),
            "paid_as_cash": money(amount - deferred),
            "extra_federal_tax_and_fica": money(into_401k),
            "cash_kept": money(cash_kept_deferring),
        },
        # Deferring puts `deferred` into the 401(k) and costs this much of the cash the household would have
        # kept. As cash, `as_cash.cash_kept` is what could go to a mortgage or loan instead.
        "take_home_given_up_by_deferring": money(cash_kept - cash_kept_deferring),
        "tax_saved_by_deferring": money(as_cash - into_401k),
        "relief_pct": round((as_cash - into_401k) / deferred * 100, 1) if deferred else 0.0,
        "notes": [
            "Both include FICA: a 401(k) deferral doesn't reduce Social Security or Medicare tax.",
            *([f"Only ${deferred:,.0f} fits under the ${LIMIT_401K:,} limit; the rest is paid as cash."]
              if deferred < amount else []),
            *([f"Deferring it all still costs ${-cash_kept_deferring:,.0f} of FICA, paid from other pay."]
              if cash_kept_deferring < 0 else []),
            "To compare with paying off a loan, use as_cash.cash_kept as the overpayment.",
        ],
    }


def money(value):
    return round(float(value), 2) if math.isfinite(value) else None


def report(r):
    out = {key: money(value) if isinstance(value, float) else value for key, value in r.items()}
    out["deduction"] = {key: money(v) if isinstance(v, float) else v for key, v in r["deduction"].items()}
    out["bracket_rate_pct"] = round(r["bracket_rate"] * 100)
    del out["bracket_rate"]
    return out


def main():
    parser = argparse.ArgumentParser(prog="household_tax.py", add_help=False)
    parser.add_argument("csv")
    parser.add_argument("--bonus")
    try:
        args = parser.parse_args()
    except SystemExit:
        print(__doc__)
        return 2
    try:
        people = load(args.csv)
        bonus = None
        if args.bonus:
            name, _, amount = args.bonus.partition("=")
            bonus = price_bonus(people, name.strip(), float(amount.replace(",", "").lstrip("$") or 0))
    except (OSError, KeyError, ValueError) as exc:
        print(json.dumps({"error": f"Couldn't work out the household's tax: {exc}"}))
        return 1
    options = options_for(people)
    result = {
        "tax_year": "2026",
        "scope": "Federal income tax, Net Investment Income Tax and employee FICA. State and local income "
        "taxes are not included.",
        "best_filing_status": options[0][0]["status"],
        "filing_options": [
            {"status": returns[0]["status"], "total_federal_tax": money(total(returns)),
             "returns": [report(r) for r in returns]}
            for returns in options
        ],
        "suggestions": suggestions(people, options),
        **({"bonus": bonus} if bonus else {}),
        "not_modeled": [
            "State and local income tax",
            "The Alternative Minimum Tax, and the mortgage interest limit on loans over $750,000",
            "The 2026 limit on itemized deductions for the 37% bracket",
            "New deductions for tips, overtime, car loan interest and people 65 or over",
            "Other credits, such as education credits, the earned income credit and the dependent care credit",
        ],
    }
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
