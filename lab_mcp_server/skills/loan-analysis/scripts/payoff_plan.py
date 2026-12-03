"""Plan paying off several debts. Usage: payoff_plan.py <debts.csv> <monthly budget> [avalanche|snowball|both]

The CSV needs the columns name,balance,annual_rate_pct,min_payment. Prints JSON.
"""

import csv
import json
import sys

MAX_MONTHS = 600
STRATEGIES = ("avalanche", "snowball", "both")


def load(path):
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    debts = []
    for row in rows:
        debts.append(
            {
                "name": row["name"],
                "balance": float(row["balance"]),
                "rate": float(row["annual_rate_pct"]),
                "min_payment": float(row["min_payment"]),
            }
        )
    if not debts:
        raise ValueError("The CSV has no debts in it.")
    return debts


def simulate(debts, budget, strategy):
    debts = [dict(d) for d in debts]
    if strategy == "avalanche":
        order = sorted(debts, key=lambda d: (-d["rate"], d["balance"]))
    else:
        order = sorted(debts, key=lambda d: (d["balance"], -d["rate"]))
    total_interest, month, paid_off = 0.0, 0, []
    while any(d["balance"] > 0.005 for d in debts):
        month += 1
        if month > MAX_MONTHS:
            raise ValueError("The budget never clears these debts: interest grows faster than the payments.")
        for debt in debts:
            if debt["balance"] > 0.005:
                interest = debt["balance"] * debt["rate"] / 1200
                debt["balance"] += interest
                total_interest += interest
        available = budget
        for debt in debts:  # Minimum payments first.
            payment = min(debt["min_payment"], debt["balance"])
            debt["balance"] -= payment
            available -= payment
        for debt in order:  # Everything left goes to the target debt, then the next.
            payment = min(available, debt["balance"])
            debt["balance"] -= payment
            available -= payment
        for debt in order:
            if debt["balance"] <= 0.005 and debt["name"] not in {p["name"] for p in paid_off}:
                paid_off.append({"name": debt["name"], "month": month})
    return {
        "strategy": strategy,
        "months_to_debt_free": month,
        "total_interest": round(total_interest, 2),
        "payoff_order": paid_off,
    }


def main():
    if len(sys.argv) not in (3, 4) or (len(sys.argv) == 4 and sys.argv[3] not in STRATEGIES):
        print(__doc__)
        return 2
    path, budget = sys.argv[1], float(sys.argv[2])
    strategy = sys.argv[3] if len(sys.argv) == 4 else "both"
    debts = load(path)
    minimums = sum(d["min_payment"] for d in debts)
    if budget < minimums:
        print(json.dumps({"error": f"The budget {budget:.2f} is below the total minimum payments {minimums:.2f}."}))
        return 1
    strategies = ("avalanche", "snowball") if strategy == "both" else (strategy,)
    plans = [simulate(debts, budget, s) for s in strategies]
    result = {"monthly_budget": budget, "total_minimum_payments": round(minimums, 2), "plans": plans}
    if len(plans) == 2:
        result["avalanche_saves"] = round(plans[1]["total_interest"] - plans[0]["total_interest"], 2)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
