# US federal tax 2026: rates and planning rules

Tax year 2026, for returns filed in 2027. The tools and the script use these figures, from IRS Rev. Proc.
2025-32 (which includes the changes made by the One Big Beautiful Bill Act) and the 2026 Social Security
and retirement plan limits. Federal only: most states also tax income, at their own rates. Check IRS.gov
before relying on them.

## Rates

| Rate | Single | Married filing jointly | Head of household |
|---|---|---|---|
| 10% | up to $12,400 | up to $24,800 | up to $17,700 |
| 12% | to $50,400 | to $100,800 | to $67,450 |
| 22% | to $105,700 | to $211,400 | to $105,700 |
| 24% | to $201,775 | to $403,550 | to $201,750 |
| 32% | to $256,225 | to $512,450 | to $256,200 |
| 35% | to $640,600 | to $768,700 | to $640,600 |
| 37% | above | above | above |

Married filing separately uses the single brackets, except that 37% starts at $384,350.

| What | Figure |
|---|---|
| Standard deduction | $16,100 single or separately, $32,200 jointly, $24,150 head of household |
| Long-term gains and qualified dividends | 0% while taxable income is up to $49,450 single, $98,900 jointly, $66,200 head of household; 15% to $545,500, $613,700 and $579,600; 20% above |
| Net Investment Income Tax | 3.8% on investment income above AGI of $200,000 single, $250,000 jointly, $125,000 separately |
| Social Security | 6.2% of wages up to $184,500 |
| Medicare | 1.45% of all wages, plus 0.9% above $200,000 single, $250,000 jointly (combined wages) |
| 401(k) deferrals | $24,500, plus $8,000 catch-up from age 50, or $11,250 at ages 60 to 63 |
| HSA | $4,400 self-only, $8,750 family coverage |
| Child tax credit | $2,200 per child under 17, up to $1,700 of it refundable; falls $50 per $1,000 of AGI over $200,000 ($400,000 jointly) |
| SALT deduction cap | $40,400 ($20,200 separately), cut by 30% of AGI over $505,000, but never below $10,000 |
| Charitable gifts | Itemizers deduct only gifts above 0.5% of AGI. Non-itemizers can deduct up to $1,000 of cash gifts ($2,000 jointly) |

**Adjusted gross income (AGI)** is income minus pre-tax 401(k) contributions and a few other
adjustments. It decides the Net Investment Income Tax, the child tax credit phase-out and the SALT cap,
which is why traditional 401(k) contributions are the main tool for all three.

## Traditional or Roth 401(k)

- **Traditional**: deferred from pay before income tax, but not before FICA. Saves tax at today's bracket
  rate; withdrawals are taxed as income in retirement.
- **Roth**: deferred after income tax. Saves nothing now; qualified withdrawals are tax-free.
- Traditional wins if the tax rate in retirement will be lower than today's bracket rate, which is
  usually true in the 22% bracket and above. Roth often wins in the 10% and 12% brackets.
- **HSA through payroll** (with a high-deductible health plan) skips income tax **and** FICA, so it's the
  cheapest dollar-for-dollar saving there is. Mention it when the user has one.
- An employer match is the best return available. Always mention it if the user hasn't.

## Traps to check every time

1. **Bracket edges.** `room_in_bracket` shows how much more income stays at the current rate. A bonus that
   crosses into the next bracket is taxed at the higher rate only on the part above the edge.
2. **The Social Security wage base.** Above $184,500 of wages, Social Security tax stops, so the marginal
   rate on more pay falls by 6.2 points.
3. **Filing separately.** Usually costs more, and loses education credits and the student loan interest
   deduction. If one spouse itemizes, the other must too. The script handles this.
4. **Itemizing.** Only worth it when mortgage interest, state and local taxes (capped) and charity beat
   the standard deduction. When they're close, bunching two years of gifts into one can help.
5. **0% capital gains.** Households with taxable income under the 0% limit can realize gains tax-free.

## 401(k) or pay off the mortgage?

Compare like with like:

1. Find what the 401(k) receives, and the cash the bonus would leave if it were taken as pay instead.
   For a household, run the script with `--bonus <person>=<amount>`: it works both out on the household's
   own return, where filing jointly, itemizing, the NIIT and the child tax credit all change the answer.
   Use `bonus.into_401k.deferred` and `bonus.as_cash.cash_kept`. For one person with only wages,
   `retirement_contribution_cost` gives the same: the traditional row's `take_home_given_up`.
2. That cash is what's available to overpay instead. With `loan-analysis`, run `amortization_schedule`
   with `lump_sum_payment` set to it. Report the interest and months saved.
3. Present both side by side: the amount that goes into the 401(k) against the amount that goes off the
   mortgage, and what each is worth.
4. Then the trade-offs, in this order:
   - **Access.** 401(k) money is locked until age 59½, apart from loans and hardship withdrawals; early
     withdrawals pay a 10% penalty on top of income tax. An overpayment can't be taken back either, but it
     lowers the payments if the user refinances.
   - **Tax on the way out.** Traditional 401(k) withdrawals are taxed as income in retirement. At a 12%
     retirement rate, $1 in the 401(k) is worth about 88 cents.
   - **Return.** An overpayment earns the mortgage rate, risk-free. A 401(k) is invested and not
     guaranteed. Mortgage interest is only deductible for itemizers.
   - **Emergency fund.** Three months' spending in cash comes before either.
5. When the 401(k) saves 24% or more in tax, or comes with a match, it usually wins on the numbers. Say so,
   then let the trade-offs decide close cases.
