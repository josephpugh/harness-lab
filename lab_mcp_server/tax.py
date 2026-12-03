"""US federal income tax and FICA arithmetic behind the tax-planning skill's tools.

Tax year 2026 (returns filed in 2027), from IRS Rev. Proc. 2025-32 and the 2026 Social Security and
retirement plan limits. Federal only: state and local income taxes aren't included. The tools cover one
earner's wages; a household's whole return, with investment income, deductions and credits, is the
skill's script. Plain functions, so they're easy to test.
"""

from __future__ import annotations

from typing import Literal, get_args

TAX_YEAR = "2026"
SCOPE = "Federal income tax and FICA on wages only. State and local income taxes are not included."

FilingStatus = Literal["single", "married_joint", "head_of_household"]
FILING_STATUSES: tuple[FilingStatus, ...] = get_args(FilingStatus)
ContributionType = Literal["traditional_401k", "roth_401k"]
CONTRIBUTION_TYPES: tuple[ContributionType, ...] = get_args(ContributionType)

STANDARD_DEDUCTION = {"single": 16_100, "married_joint": 32_200, "head_of_household": 24_150}
RATES = (0.10, 0.12, 0.22, 0.24, 0.32, 0.35, 0.37)
# The top of each bracket's taxable income; the 37% bracket has no top.
BRACKET_TOPS = {
    "single": (12_400, 50_400, 105_700, 201_775, 256_225, 640_600),
    "married_joint": (24_800, 100_800, 211_400, 403_550, 512_450, 768_700),
    "head_of_household": (17_700, 67_450, 105_700, 201_750, 256_200, 640_600),
}
SOCIAL_SECURITY_RATE, SOCIAL_SECURITY_WAGE_BASE = 0.062, 184_500
MEDICARE_RATE, ADDITIONAL_MEDICARE_RATE = 0.0145, 0.009
# Additional Medicare tax applies to wages over these amounts (a couple's combined wages when filing jointly).
ADDITIONAL_MEDICARE_THRESHOLD = {"single": 200_000, "married_joint": 250_000, "head_of_household": 200_000}
LIMIT_401K, CATCH_UP_50, CATCH_UP_60_TO_63 = 24_500, 8_000, 11_250


def income_tax(taxable_income: float, status: FilingStatus) -> dict:
    """Tax on ordinary taxable income, with the amount taxed at each rate and the room left in the top bracket."""
    tops = (*BRACKET_TOPS[status], float("inf"))
    tax, bottom, rate, room = 0.0, 0.0, RATES[0], 0.0
    by_rate: dict[str, float] = {}
    for top, bracket_rate in zip(tops, RATES, strict=True):
        taxed = max(0.0, min(taxable_income, top) - bottom)
        if taxed:
            by_rate[f"{bracket_rate:.0%}"] = taxed
            tax += taxed * bracket_rate
        if taxable_income < top:
            rate, room = bracket_rate, top - taxable_income
            break
        bottom = top
    return {"income_tax": tax, "by_rate": by_rate, "bracket_rate": rate, "room_in_bracket": room}


def fica(wages: float, status: FilingStatus) -> dict[str, float]:
    """Employee Social Security and Medicare tax. 401(k) contributions, traditional or Roth, don't reduce it."""
    social_security = min(wages, SOCIAL_SECURITY_WAGE_BASE) * SOCIAL_SECURITY_RATE
    medicare = wages * MEDICARE_RATE
    additional = max(0.0, wages - ADDITIONAL_MEDICARE_THRESHOLD[status]) * ADDITIONAL_MEDICARE_RATE
    total = social_security + medicare + additional
    return {"social_security": social_security, "medicare": medicare + additional, "fica": total}


def _check(salary: float, contribution: float, status: str, kind: str) -> None:
    if status not in FILING_STATUSES:
        raise ValueError(f"filing_status must be one of {', '.join(FILING_STATUSES)}.")
    if kind not in CONTRIBUTION_TYPES:
        raise ValueError(f"contribution_type must be one of {', '.join(CONTRIBUTION_TYPES)}.")
    if not 0 <= contribution <= salary:
        raise ValueError("The 401(k) contribution must be between 0 and the salary.")
    if contribution > LIMIT_401K + CATCH_UP_60_TO_63:
        raise ValueError(
            f"${contribution:,.0f} is over the most anyone can defer into a 401(k) in 2026 "
            f"(${LIMIT_401K:,} plus a catch-up of up to ${CATCH_UP_60_TO_63:,})."
        )


def _pay(salary: float, status: FilingStatus, contribution: float, kind: ContributionType) -> dict:
    """A year's pay with `contribution` deferred into a 401(k). Assumes the salary is the household's only income."""
    _check(salary, contribution, status, kind)
    # A traditional contribution comes out of pay before income tax; a Roth one after it. Both pay FICA.
    agi = salary - contribution if kind == "traditional_401k" else salary
    taxable = max(0.0, agi - STANDARD_DEDUCTION[status])
    tax = income_tax(taxable, status)
    payroll = fica(salary, status)
    take_home = salary - contribution - tax["income_tax"] - payroll["fica"]
    return {**tax, **payroll, "adjusted_gross_income": agi, "taxable_income": taxable, "take_home": take_home}


def _notes(salary: float, pay: dict, status: FilingStatus) -> list[str]:
    notes = []
    if salary > SOCIAL_SECURITY_WAGE_BASE:
        notes.append(
            f"Wages above ${SOCIAL_SECURITY_WAGE_BASE:,} aren't subject to Social Security tax, so each extra "
            "dollar of pay is taxed 6.2 points less than below it."
        )
    if salary > ADDITIONAL_MEDICARE_THRESHOLD[status]:
        notes.append(
            f"Wages over ${ADDITIONAL_MEDICARE_THRESHOLD[status]:,} pay the 0.9% Additional Medicare Tax "
            f"({'combined wages, for a married couple filing jointly' if status == 'married_joint' else 'this filer'})."
        )
    if pay["room_in_bracket"] < 10_000 and pay["bracket_rate"] < RATES[-1]:
        notes.append(
            f"Only ${pay['room_in_bracket']:,.0f} more taxable income stays in the {pay['bracket_rate']:.0%} bracket. "
            "A traditional 401(k) contribution keeps more of a raise or bonus out of the next one."
        )
    return notes


def take_home_pay(
    salary: float,
    filing_status: FilingStatus = "single",
    retirement_contribution: float = 0,
    contribution_type: ContributionType = "traditional_401k",
) -> dict:
    pay = _pay(salary, filing_status, retirement_contribution, contribution_type)
    next_dollars = _pay(salary + 100, filing_status, retirement_contribution, contribution_type)
    notes = _notes(salary, pay, filing_status)
    if retirement_contribution > LIMIT_401K:
        notes.append(f"Contributions over ${LIMIT_401K:,} need catch-up eligibility (age 50 or over).")
    return {
        "tax_year": TAX_YEAR,
        "scope": SCOPE,
        "filing_status": filing_status,
        "salary": round(salary, 2),
        "retirement_contribution": round(retirement_contribution, 2),
        "contribution_type": contribution_type,
        "adjusted_gross_income": round(pay["adjusted_gross_income"], 2),
        "standard_deduction": STANDARD_DEDUCTION[filing_status],
        "taxable_income": round(pay["taxable_income"], 2),
        "taxed_at": {rate: round(amount, 2) for rate, amount in pay["by_rate"].items()},
        "federal_income_tax": round(pay["income_tax"], 2),
        "social_security": round(pay["social_security"], 2),
        "medicare": round(pay["medicare"], 2),
        "take_home": round(pay["take_home"], 2),
        "take_home_monthly": round(pay["take_home"] / 12, 2),
        "effective_rate_pct": round((pay["income_tax"] + pay["fica"]) / salary * 100, 1),
        "bracket_rate_pct": round(pay["bracket_rate"] * 100),
        "room_in_bracket": round(pay["room_in_bracket"], 2),
        # Federal income tax and FICA on the next $100 of pay: the rate a raise or bonus is taxed at.
        "marginal_rate_pct": round(100 - (next_dollars["take_home"] - pay["take_home"]), 1),
        "notes": notes,
    }


def retirement_contribution_cost(salary: float, contribution: float, filing_status: FilingStatus = "single") -> dict:
    """What a 401(k) contribution costs in take-home pay this year, traditional and Roth, cheapest first."""
    before = _pay(salary, filing_status, 0, "traditional_401k")
    rows = []
    for kind in CONTRIBUTION_TYPES:
        after = _pay(salary, filing_status, contribution, kind)
        given_up = before["take_home"] - after["take_home"]
        rows.append(
            {
                "type": kind,
                "account_receives": round(contribution, 2),
                "take_home_given_up": round(given_up, 2),
                "income_tax_saved_now": round(before["income_tax"] - after["income_tax"], 2),
                "relief_pct": round((1 - given_up / contribution) * 100, 1) if contribution else 0.0,
                "taxed_later": "as income when withdrawn" if kind == "traditional_401k" else "tax-free, if qualified",
            }
        )
    rows.sort(key=lambda row: row["take_home_given_up"])
    warnings = []
    if contribution > LIMIT_401K:
        warnings.append(
            f"${contribution:,.0f} is over the ${LIMIT_401K:,} limit on 401(k) deferrals. The excess needs catch-up "
            f"eligibility: ${CATCH_UP_50:,} from age 50, or ${CATCH_UP_60_TO_63:,} at ages 60 to 63."
        )
        if salary > 150_000:
            warnings.append(
                "With more than $150,000 of FICA wages last year, catch-up contributions must go in as Roth."
            )
    rate = before["bracket_rate"]
    return {
        "tax_year": TAX_YEAR,
        "scope": SCOPE,
        "filing_status": filing_status,
        "salary": round(salary, 2),
        "contribution": round(contribution, 2),
        # If the money is taken as pay instead, the traditional row's take_home_given_up is the cash left to spend.
        "types": rows,
        "bracket_rate_pct": round(rate * 100),
        "notes": [
            (
                f"Traditional saves {rate:.0%} federal tax now, and withdrawals are taxed later. Roth saves nothing "
                "now, and qualified withdrawals are tax-free. Traditional comes out ahead if the tax rate in "
                f"retirement is below {rate:.0%}."
            ),
            "Neither type lowers FICA. An employer match isn't included: always mention it.",
        ],
        "warnings": warnings,
    }
