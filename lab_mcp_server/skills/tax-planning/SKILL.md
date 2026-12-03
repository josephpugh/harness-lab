---
name: tax-planning
description: Plan US federal income tax for 2026. Use for take-home pay, tax brackets and marginal rates, bonuses, traditional or Roth 401(k) contributions, and a household's whole federal return, including filing jointly or separately, itemizing, capital gains and dividends, the child tax credit, and ways to pay less tax.
allowed-tools: take_home_pay retirement_contribution_cost
---

# Tax planning

Loading this skill gives you two calculation tools, `take_home_pay` and `retirement_contribution_cost`,
and a script, `scripts/household_tax.py`. Base every figure on their output. Never work out tax yourself.

1. Read `references/us-tax-2026.md` before you answer. It has the rates, the traps to check for, and how
   to compare a 401(k) contribution with paying off a loan.
2. Choose between the tools and the script first:
   - **The tools** answer questions about **one person's wages**: take-home pay, the rate a raise or bonus
     is taxed at, or what a 401(k) contribution costs.
   - **The script** answers everything about **a household's whole return**: two people, filing jointly
     or separately, any income besides wages (interest, dividends, capital gains), itemized deductions
     (mortgage interest, state and local taxes, charity), children and the child tax credit, a whole year's
     tax bill, or "how can we pay less tax?". The tools can't do any of these, so don't approximate them
     with the tools. The script also prices **a bonus for someone in the household**, as cash or into
     their 401(k), on the household's real return.
3. **Using the script.** If the user mentions "our" taxes, a household, or a file, look in the workspace for
   a CSV with the script's columns (`household.csv` is the usual name) and read it. If there is none, write
   one from what the user told you with the `file_access_*` tools, then run the script with
   `["<file>.csv"]`, or `["<file>.csv", "--bonus", "<person>=<amount>"]` for a bonus. The columns are
   `person,wages,pretax_401k,interest,qualified_dividends,long_term_gains,state_local_tax,mortgage_interest,charity,children`,
   one row for a single filer or two for a married couple. It runs on the user's machine, so the file
   never leaves it. Its output has:
   - `filing_options`: each way the household can file, cheapest first, with every return's AGI,
     deduction, taxes and credits.
   - `suggestions`: ways to pay less, each already priced by working the return out again with the change
     made. Present these as the main result, with their dollar figures.
   - `not_modeled`: what the estimate leaves out. Mention anything on it that applies to the user.
   - `bonus` (with `--bonus`): the bonus taken as cash against deferred into the 401(k), with the extra tax
     and the cash kept each way. Use these figures, not the tools, for anyone in a household.
4. **Using the tools.**
   - Take-home pay, or the rate a raise or bonus is taxed at: `take_home_pay`. For a bonus, call it with
     the salary plus the bonus, and read `marginal_rate_pct` and `notes`.
   - A 401(k) contribution, traditional or Roth, or putting a bonus into a 401(k):
     `retirement_contribution_cost` with the year's pay including any bonus. The traditional row's
     `take_home_given_up` is also the cash the user would keep if they took the money as pay instead.
   - Pass `filing_status`: `single`, `married_joint` or `head_of_household`. For a married couple with two
     incomes, use the script instead.
5. If the alternative to a 401(k) contribution is overpaying a mortgage or paying off a loan, also load the
   `loan-analysis` skill and use `amortization_schedule` with `lump_sum_payment` set to the cash the user
   would keep: `as_cash.cash_kept` from the script's `bonus` for a household, or the traditional row's
   `take_home_given_up` from `retirement_contribution_cost` for one person. Compare the two as the
   reference describes.
6. Answer with the headline first, then a table of the figures, then one next step. State your assumptions:
   the tax year, the filing status, that the figures are federal only (state income tax is extra), and
   anything the user didn't give you.
7. This is general information, not tax advice. Say so once, briefly.
