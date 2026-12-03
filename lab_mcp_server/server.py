"""The MCP server: the harness's instructions, three skills, and the tools those skills use."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import finance, tax, visuals
from .skills_extension import SkillsExtension

HERE = Path(__file__).parent
INSTRUCTIONS_URI = "harness://instructions/agent"

# Pure calculations: they read nothing and change nothing, so hosts can run them without asking.
CALCULATION = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

Money = Annotated[float, Field(gt=0, description="Amount borrowed.")]
Rate = Annotated[float, Field(ge=0, le=100, description="Nominal annual interest rate in percent, e.g. 5.25.")]
Years = Annotated[float, Field(gt=0, le=finance.MAX_TERM_YEARS, description="Repayment term in years.")]
Salary = Annotated[float, Field(gt=0, le=10_000_000, description="Gross annual wages in dollars, including any bonus.")]
Status = Annotated[
    tax.FilingStatus,
    Field(description="Federal filing status. married_joint assumes this salary is the couple's only income."),
]


def create_server(log_level: str = "WARNING") -> MCPServer:
    server = MCPServer(
        name="harness-lab-skills",
        title="Harness Lab skills",
        instructions="Serves the Harness Lab agent's instructions, plus skills and the tools they use.",
        version="0.1.0",
        # Every skill file is a separate resources/read request, so INFO logs a line for each one.
        log_level=log_level,  # type: ignore[arg-type]
        extensions=[SkillsExtension(HERE / "skills")],
    )

    @server.resource(
        INSTRUCTIONS_URI,
        name="agent-instructions",
        title="Agent instructions",
        description="The Harness Lab agent's system instructions. The harness reads this at startup.",
        mime_type="text/markdown",
    )
    def agent_instructions() -> str:
        return (HERE / "agent-instructions.md").read_text(encoding="utf-8")

    # --- loan-analysis ------------------------------------------------------------------------

    @server.tool(annotations=CALCULATION)
    def loan_payment(principal: Money, annual_rate_pct: Rate, term_years: Years) -> dict[str, Any]:
        """Monthly payment, total paid and total interest for a repayment loan."""
        return finance.loan_payment(principal, annual_rate_pct, term_years)

    @server.tool(annotations=CALCULATION)
    def amortization_schedule(
        principal: Money,
        annual_rate_pct: Rate,
        term_years: Years,
        extra_monthly_payment: Annotated[float, Field(ge=0, description="Overpayment added every month.")] = 0,
        lump_sum_payment: Annotated[
            float, Field(ge=0, description="A one-off overpayment made now. The monthly payment stays the same.")
        ] = 0,
    ) -> dict[str, Any]:
        """Year-by-year interest, principal and balance. With an overpayment, also the interest and months saved."""
        return finance.amortization_schedule(
            principal, annual_rate_pct, term_years, extra_monthly_payment, lump_sum_payment
        )

    @server.tool(annotations=CALCULATION)
    def compare_loans(
        offers: Annotated[list[finance.LoanOffer], Field(min_length=1, max_length=10)],
        horizon_years: Annotated[
            float | None, Field(gt=0, description="How long the borrower expects to keep the loan, if shorter.")
        ] = None,
    ) -> dict[str, Any]:
        """Rank loan offers by total cost, including fees, with each offer's effective APR."""
        return finance.compare_loans(offers, horizon_years)

    # --- tax-planning -------------------------------------------------------------------------

    @server.tool(annotations=CALCULATION)
    def take_home_pay(
        salary: Salary,
        filing_status: Status = "single",
        retirement_contribution: Annotated[
            float, Field(ge=0, description="Yearly amount the employee defers into a 401(k), if any.")
        ] = 0,
        contribution_type: Annotated[
            tax.ContributionType, Field(description="Whether the 401(k) contribution is traditional or Roth.")
        ] = "traditional_401k",
    ) -> dict[str, Any]:
        """US federal income tax, Social Security, Medicare and take-home pay on one person's wages for 2026, with
        the marginal rate on the next dollar of pay and the room left in the tax bracket. Wages only: for a
        household's return with investment income, deductions or credits, use the skill's script."""
        return tax.take_home_pay(salary, filing_status, retirement_contribution, contribution_type)

    @server.tool(annotations=CALCULATION)
    def retirement_contribution_cost(
        salary: Salary,
        contribution: Annotated[float, Field(gt=0, description="Yearly amount to defer into the 401(k).")],
        filing_status: Status = "single",
    ) -> dict[str, Any]:
        """How much take-home pay a 401(k) contribution really costs this year, traditional and Roth, cheapest
        first. The traditional row's take-home given up is also the cash left if the money is taken as pay."""
        return tax.retirement_contribution_cost(salary, contribution, filing_status)

    # --- data-visualization -------------------------------------------------------------------
    # They draw and check, and return the image: nothing is saved here, so they're calculations too.
    visuals.register(server, CALCULATION)

    return server
