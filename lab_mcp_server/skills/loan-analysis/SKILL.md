---
name: loan-analysis
description: Analyse loans, mortgages and debts. Use for monthly payments, total interest, overpayments, comparing loan offers, affordability, or planning how to pay off several debts.
allowed-tools: loan_payment amortization_schedule compare_loans
---

# Loan analysis

Loading this skill gives you three calculation tools: `loan_payment`, `amortization_schedule` and
`compare_loans`. Base every figure on their output or the script's output. Never do the arithmetic yourself.

1. Read `references/lending-rules.md` before you answer. It defines affordability limits, the stress
   test and how to present results.
2. Pick the tool for the question:
   - One loan's cost: `loan_payment`.
   - Overpaying, or how the balance falls over time: `amortization_schedule`, with `extra_monthly_payment`
     for a regular overpayment or `lump_sum_payment` for a one-off amount such as a bonus.
   - Two or more offers: `compare_loans`. Set `horizon_years` when the user expects to refinance or
     sell before the term ends, because fees then matter more than the rate.
   - Affordability: `loan_payment` at the quoted rate **and** at the stress-test rate.
3. Paying off several debts listed in a CSV file in the workspace: run `scripts/payoff_plan.py` with
   `["<file>.csv", "<monthly budget>", "both"]`. The CSV needs the columns
   `name,balance,annual_rate_pct,min_payment`. The script runs on the user's machine, so the file
   never leaves it.
4. If the money for an overpayment could go into a 401(k) instead, or the question depends on tax or
   take-home pay, also load the `tax-planning` skill. Use its after-tax figures as the overpayment, and
   compare the options as its reference describes.
5. Answer with the headline first (the payment, cost or recommendation), then the evidence, then one
   next step. State every assumption you made, such as a rate or term the user didn't give.
6. This is general information, not regulated financial advice. Say so once, briefly.
