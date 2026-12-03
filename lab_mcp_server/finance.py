"""Loan arithmetic behind the loan-analysis skill's tools. Plain functions, so they're easy to test."""

from __future__ import annotations

from pydantic import BaseModel, Field

MAX_TERM_YEARS = 50


class LoanOffer(BaseModel):
    name: str = Field(description="A short label for the offer, such as 'Bank A 5-year fix'.")
    principal: float = Field(gt=0, description="Amount borrowed.")
    annual_rate_pct: float = Field(ge=0, le=100, description="Nominal annual interest rate, e.g. 5.25.")
    term_years: float = Field(gt=0, le=MAX_TERM_YEARS, description="Repayment term in years.")
    upfront_fees: float = Field(default=0, ge=0, description="Arrangement or broker fees paid at the start.")


def monthly_payment(principal: float, annual_rate_pct: float, months: int) -> float:
    rate = annual_rate_pct / 1200
    if rate == 0:
        return principal / months
    return principal * rate / (1 - (1 + rate) ** -months)


def _months(term_years: float) -> int:
    if not 0 < term_years <= MAX_TERM_YEARS:
        raise ValueError(f"term_years must be between 0 and {MAX_TERM_YEARS}.")
    return round(term_years * 12)


def _simulate(principal: float, annual_rate_pct: float, payment: float, extra: float) -> list[dict[str, float]]:
    """Month-by-month interest and principal until the balance is cleared."""
    rate, balance, months = annual_rate_pct / 1200, principal, []
    while balance > 0.005 and len(months) < MAX_TERM_YEARS * 12 + 1:
        interest = balance * rate
        paid = min(payment + extra, balance + interest)
        balance -= paid - interest
        months.append({"interest": interest, "principal": paid - interest, "balance": max(balance, 0.0)})
    return months


def loan_payment(principal: float, annual_rate_pct: float, term_years: float) -> dict[str, float | int]:
    months = _months(term_years)
    payment = monthly_payment(principal, annual_rate_pct, months)
    return {
        "monthly_payment": round(payment, 2),
        "months": months,
        "total_paid": round(payment * months, 2),
        "total_interest": round(payment * months - principal, 2),
    }


def amortization_schedule(
    principal: float,
    annual_rate_pct: float,
    term_years: float,
    extra_monthly_payment: float = 0,
    lump_sum_payment: float = 0,
) -> dict[str, object]:
    """A lump sum is paid at the start. The monthly payment stays the same, so the term shortens."""
    if not 0 <= lump_sum_payment < principal:
        raise ValueError("lump_sum_payment must be at least 0 and less than the principal.")
    months = _months(term_years)
    payment = monthly_payment(principal, annual_rate_pct, months)
    schedule = _simulate(principal - lump_sum_payment, annual_rate_pct, payment, extra_monthly_payment)
    years = []
    for start in range(0, len(schedule), 12):
        chunk = schedule[start : start + 12]
        years.append(
            {
                "year": start // 12 + 1,
                "interest_paid": round(sum(m["interest"] for m in chunk), 2),
                "principal_paid": round(sum(m["principal"] for m in chunk), 2),
                "closing_balance": round(chunk[-1]["balance"], 2),
            }
        )
    result: dict[str, object] = {
        "monthly_payment": round(payment, 2),
        "extra_monthly_payment": round(extra_monthly_payment, 2),
        "lump_sum_payment": round(lump_sum_payment, 2),
        "months_to_payoff": len(schedule),
        "total_interest": round(sum(m["interest"] for m in schedule), 2),
        "by_year": years,
    }
    if extra_monthly_payment or lump_sum_payment:
        baseline = _simulate(principal, annual_rate_pct, payment, 0)
        result["months_saved"] = len(baseline) - len(schedule)
        result["interest_saved"] = round(sum(m["interest"] for m in baseline) - sum(m["interest"] for m in schedule), 2)
    return result


def _effective_apr(offer: LoanOffer, payment: float, months: int) -> float:
    """The annual rate at which the payments repay only the money actually received (principal - fees)."""
    received = offer.principal - offer.upfront_fees
    if received <= 0:
        raise ValueError(f"{offer.name}: fees can't be as large as the loan.")

    def present_value(annual_pct: float) -> float:
        rate = annual_pct / 1200
        return payment * months if rate == 0 else payment * (1 - (1 + rate) ** -months) / rate

    low, high = 0.0, 200.0
    for _ in range(100):  # Bisection: present value falls as the rate rises.
        mid = (low + high) / 2
        low, high = (mid, high) if present_value(mid) > received else (low, mid)
    return round((low + high) / 2, 2)


def compare_loans(offers: list[LoanOffer], horizon_years: float | None = None) -> dict[str, object]:
    if not offers:
        raise ValueError("Give at least one offer.")
    rows = []
    for offer in offers:
        months = _months(offer.term_years)
        payment = monthly_payment(offer.principal, offer.annual_rate_pct, months)
        row: dict[str, object] = {
            "name": offer.name,
            "monthly_payment": round(payment, 2),
            "total_cost_full_term": round(payment * months - offer.principal + offer.upfront_fees, 2),
            "effective_apr_pct": _effective_apr(offer, payment, months),
        }
        if horizon_years:
            held = min(_months(horizon_years), months)
            schedule = _simulate(offer.principal, offer.annual_rate_pct, payment, 0)[:held]
            row["cost_over_horizon"] = round(sum(m["interest"] for m in schedule) + offer.upfront_fees, 2)
            row["balance_at_horizon"] = round(schedule[-1]["balance"], 2)
        rows.append(row)
    key = "cost_over_horizon" if horizon_years else "total_cost_full_term"
    rows.sort(key=lambda row: row[key])  # type: ignore[arg-type, return-value]
    return {"ranked_by": key, "horizon_years": horizon_years, "offers": rows}
