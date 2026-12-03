"""The MCP server, and how the harness reads skills from it. No model calls, so these run without OPENAI_API_KEY."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import itertools
import json
import shutil
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar

import pytest
from agent_framework import AgentSession, ChatResponse, ChatResponseUpdate, Content, Message, SessionContext
from mcp import Client, MCPError
from mcp.types import BlobResourceContents, Request, RequestParams, TextResourceContents
from pydantic import BaseModel, ConfigDict

from harness_lab import runtime as runtime_module
from harness_lab.agent import LocalHistoryOpenAIClient
from harness_lab.config import ROOT, Settings
from harness_lab.remote import INSTRUCTIONS_URI, RemoteServer, connect
from harness_lab.remote_skills import SKILLS_EXTENSION, SkillToolGrants, SkillVerificationError
from harness_lab.runtime import Runtime
from harness_lab.tools import make_script_runner
from lab_mcp_server import finance, tax
from lab_mcp_server.server import create_server


class AnyResult(BaseModel):
    model_config = ConfigDict(extra="allow")


class GetParams(RequestParams):
    uri: str


class GetRequest(Request[GetParams, str]):
    method: str = "skills/get"
    params: GetParams


@asynccontextmanager
async def connected(workspace: Path) -> AsyncIterator[RemoteServer]:
    """The harness's connection to an in-process server.

    Not a fixture: the MCP client must be closed in the task that opened it, and pytest-asyncio
    tears fixtures down in a different one.
    """
    (workspace / "debts.csv").write_text((ROOT / "workspace" / "debts.csv").read_text())
    async with AsyncExitStack() as stack:
        yield await connect(create_server(), stack, make_script_runner(workspace))


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


# --- The server ------------------------------------------------------------------------------------


async def test_server_lists_each_skill_with_digests_that_match_what_it_serves() -> None:
    async with Client(create_server()) as client:
        assert SKILLS_EXTENSION in (client.server_capabilities.extensions or {})
        assert client.server_capabilities.resources is not None  # The SEP requires the resources capability.
        listed = await client.session.send_request(Request(method="skills/list", params={}), AnyResult)
        skills = listed.model_dump()["skills"]
        assert sorted(s["frontmatter"]["name"] for s in skills) == ["data-visualization", "loan-analysis", "tax-planning"]
        for skill in skills:
            uris = [ref["uri"] for ref in skill["resources"]]
            assert skill["uri"] in uris  # The file list includes SKILL.md itself.
            assert any("/references/" in uri for uri in uris)
            # The finance skills come with scripts; data-visualization's tools run in the harness instead.
            assert any("/scripts/" in uri for uri in uris) == (skill["frontmatter"]["name"] != "data-visualization")
            assert skill["frontmatter"]["allowed-tools"]
            for ref in skill["resources"]:
                content = (await client.read_resource(ref["uri"])).contents[0]
                data = (
                    base64.b64decode(content.blob)
                    if isinstance(content, BlobResourceContents)
                    else content.text.encode("utf-8")
                )
                assert (sha256(data), len(data)) == (ref["digest"], ref["size"])


async def test_skills_get_returns_one_skill_and_rejects_unknown_uris() -> None:
    async with Client(create_server()) as client:
        uri = "skill://loan-analysis/SKILL.md"
        result = await client.session.send_request(GetRequest(params=GetParams(uri=uri)), AnyResult)
        assert result.model_dump()["skill"]["uri"] == uri
        with pytest.raises(MCPError):
            await client.session.send_request(GetRequest(params=GetParams(uri="skill://nope/SKILL.md")), AnyResult)


async def test_instructions_resource() -> None:
    async with Client(create_server()) as client:
        content = (await client.read_resource(INSTRUCTIONS_URI)).contents[0]
        assert isinstance(content, TextResourceContents)
        assert "research and analysis assistant" in content.text


def test_finance_and_tax_calculations() -> None:
    assert finance.loan_payment(250_000, 5, 25)["monthly_payment"] == 1461.48
    overpaid = finance.amortization_schedule(250_000, 5, 25, 200)
    assert overpaid["months_saved"] > 0 and overpaid["interest_saved"] > 0
    lump_sum = finance.amortization_schedule(240_000, 4.8, 22, lump_sum_payment=5_700)
    assert lump_sum["monthly_payment"] == finance.loan_payment(240_000, 4.8, 22)["monthly_payment"]
    assert (lump_sum["months_saved"], lump_sum["interest_saved"]) == (10, 10331.33)
    offers = [
        finance.LoanOffer(name="Fee", principal=200_000, annual_rate_pct=4.2, term_years=25, upfront_fees=1999),
        finance.LoanOffer(name="No fee", principal=200_000, annual_rate_pct=4.5, term_years=25),
    ]
    assert [o["name"] for o in finance.compare_loans(offers)["offers"]] == ["Fee", "No fee"]  # Over 25 years.
    assert [o["name"] for o in finance.compare_loans(offers, 2)["offers"]] == ["No fee", "Fee"]  # Over 2 years.

    # Worked by hand, single: $95,000 - $16,100 = $78,900 taxable. 10% of $12,400, 12% of $38,000, 22% of $28,500.
    pay = tax.take_home_pay(95_000)
    assert (pay["taxable_income"], pay["federal_income_tax"]) == (78_900, 12_070)
    assert (pay["social_security"], pay["medicare"], pay["take_home"]) == (5890, 1377.5, 75662.5)
    assert (pay["marginal_rate_pct"], pay["room_in_bracket"]) == (29.6, 26_800)  # 22% plus 7.65% FICA.
    # $205,000: Social Security stops at $184,500, and Additional Medicare starts at $200,000.
    high = tax.take_home_pay(205_000)
    assert (high["federal_income_tax"], high["social_security"], high["medicare"]) == (37_934, 11_439, 3017.5)
    assert high["marginal_rate_pct"] == 26.4  # 24% + 1.45% + 0.9%, with no Social Security.
    assert len(high["notes"]) == 2
    # A Roth contribution doesn't change this year's tax; a traditional one is taken off before it.
    assert tax.take_home_pay(95_000, "single", 10_000, "roth_401k")["federal_income_tax"] == 12_070
    assert tax.take_home_pay(95_000, "single", 10_000)["federal_income_tax"] == 9870
    # A $20,000 bonus deferred from $205,000 saves 24%, so it costs $15,200 of take-home pay.
    types = tax.retirement_contribution_cost(205_000, 20_000)["types"]
    assert [(t["type"], t["take_home_given_up"]) for t in types] == [("traditional_401k", 15_200), ("roth_401k", 20_000)]
    assert tax.take_home_pay(240_000, "married_joint")["federal_income_tax"] == 35_140
    with pytest.raises(ValueError):
        tax.take_home_pay(30_000, "single", 40_000)
    with pytest.raises(ValueError):
        tax.take_home_pay(200_000, "single", 40_000)  # Over the most anyone can defer.


# --- The harness's side ----------------------------------------------------------------------------


async def test_harness_reads_instructions_skills_and_tools(tmp_path: Path) -> None:
    async with connected(tmp_path) as remote:
        assert "research and analysis assistant" in remote.instructions
        assert sorted(remote.skills.skills) == ["data-visualization", "loan-analysis", "tax-planning"]
        # Every server tool is a pure calculation, so none needs approval once a skill has granted it.
        assert {t.name: t.approval_mode for t in remote.tools} == dict.fromkeys(
            ["loan_payment", "amortization_schedule", "compare_loans", "take_home_pay", "retirement_contribution_cost",
             "render_chart", "show_svg"],
            "never_require",
        )
        skill = remote.skills.find("Loan-Analysis")
        assert skill is not None
        assert skill.tool_names == ["loan_payment", "amortization_schedule", "compare_loans"]
        assert "Files in this skill: references/lending-rules.md, scripts/payoff_plan.py" in await skill.get_content()


async def test_only_listed_files_can_be_read_and_each_is_verified(tmp_path: Path) -> None:
    async with connected(tmp_path) as remote:
        skill = remote.skills.find("loan-analysis")
        assert skill is not None
        resource = await skill.get_resource("references/lending-rules.md")
        assert resource is not None and "Stress test" in await resource.read()
        for name in ("../tax-planning/SKILL.md", "references/missing.md", "/etc/passwd"):
            assert await skill.get_resource(name) is None
        name = "references/lending-rules.md"
        skill.files[name] = skill.files[name].model_copy(update={"digest": sha256(b"something else")})
        with pytest.raises(SkillVerificationError):
            await skill.get_resource(name)


async def test_changed_frontmatter_is_rejected(tmp_path: Path) -> None:
    async with connected(tmp_path) as remote:
        skill = remote.skills.find("tax-planning")
        assert skill is not None
        skill.entry.frontmatter["allowed-tools"] = "take_home_pay"  # The listing no longer matches SKILL.md.
        with pytest.raises(SkillVerificationError):
            await skill.get_content()


async def test_script_runs_locally_from_verified_source(tmp_path: Path) -> None:
    async with connected(tmp_path) as remote:
        skill = remote.skills.find("loan-analysis")
        assert skill is not None
        assert await skill.get_script("references/lending-rules.md") is None  # Only scripts/*.py can run.
        script = await skill.get_script("scripts/payoff_plan.py")
        assert script is not None
        result = json.loads(await script.run(skill, ["debts.csv", "600", "both"]))
        assert result["avalanche_saves"] > 0  # The workspace sample pays off in a different order each way.
        assert await script.run(skill, {"file": "debts.csv"}) == "Error: args must be a JSON array of strings."


async def test_household_script_agrees_with_the_tax_tools(tmp_path: Path) -> None:
    columns = "person,wages,pretax_401k,interest,qualified_dividends,long_term_gains,state_local_tax,mortgage_interest,charity,children\n"
    (tmp_path / "single.csv").write_text(columns + "Jo,205000,0,0,0,0,0,0,0,0\n")
    shutil.copy(ROOT / "workspace" / "household.csv", tmp_path / "household.csv")
    async with connected(tmp_path) as remote:
        skill = remote.skills.find("tax-planning")
        assert skill is not None
        script = await skill.get_script("scripts/household_tax.py")
        assert script is not None
        single = json.loads(await script.run(skill, ["single.csv"]))
        couple = json.loads(await script.run(skill, ["household.csv"]))

    # Wages only: the same figures as the server's tool.
    tool = tax.take_home_pay(205_000)
    jo = single["filing_options"][0]["returns"][0]
    assert (jo["status"], jo["income_tax"]) == ("single", tool["federal_income_tax"])
    assert jo["fica"] == tool["social_security"] + tool["medicare"]

    # The sample couple, worked by hand. Jointly: AGI $261,100 (wages after 401(k)s, plus $10,600 of investment
    # income). Itemizing wins: $16,000 of SALT, $27,100 of mortgage interest, and the $2,294.50 of $3,600 in gifts
    # above 0.5% of AGI, against a $34,200 standard deduction. Ordinary income of $207,305.50 is in 22%; $8,400 of
    # gains and dividends at 15%; $4,400 of child tax credit. All $10,600 of investment income pays the 3.8% NIIT.
    # FICA: Alex's Social Security stops at $184,500, and $8,000 of combined wages pays Additional Medicare.
    assert couple["best_filing_status"] == "married_joint"
    joint = couple["filing_options"][0]["returns"][0]
    assert (joint["adjusted_gross_income"], joint["deduction"]["used"], joint["deduction"]["amount"]) == (
        261_100,
        "itemized",
        45_394.5,
    )
    assert (joint["ordinary_income_tax"], joint["capital_gains_tax"], joint["child_tax_credit"]) == (35_031.21, 1260, 4400)
    assert (joint["net_investment_income_tax"], joint["fica"], joint["total_federal_tax"]) == (402.8, 19_716, 52_010.01)
    # Separately, Alex itemizes, so Sam has to as well, even though Sam's standard deduction would be bigger.
    separate = couple["filing_options"][1]["returns"]
    assert [r["deduction"]["used"] for r in separate] == ["itemized", "itemized"]
    suggestions = couple["suggestions"]
    assert suggestions[0].startswith("File jointly: it costs $1,195 less")
    assert any("Alex can still defer $20,000" in s for s in suggestions)
    assert any("Net Investment Income Tax" in s for s in suggestions)


async def test_household_script_prices_a_bonus_as_cash_or_into_the_401k(tmp_path: Path) -> None:
    shutil.copy(ROOT / "workspace" / "household.csv", tmp_path / "household.csv")
    async with connected(tmp_path) as remote:
        skill = remote.skills.find("tax-planning")
        assert skill is not None
        script = await skill.get_script("scripts/household_tax.py")
        assert script is not None
        bonus = json.loads(await script.run(skill, ["household.csv", "--bonus", "alex=20000"]))["bonus"]
        missing = await script.run(skill, ["household.csv", "--bonus", "Jo=1000"])
    # As cash: $4,094.50 left in the 22% bracket, then 24% on the other $16,005.50 (the gifts floor rises by $100,
    # so taxable income rises by $20,100). Plus FICA: Alex is over the Social Security wage base, so 1.45%
    # Medicare and 0.9% Additional Medicare, $470.
    assert bonus["person"] == "Alex"
    assert bonus["as_cash"] == {"extra_federal_tax_and_fica": 5212.11, "cash_kept": 14_787.89, "tax_rate_on_bonus_pct": 26.1}
    # Deferred: AGI doesn't change, so only the FICA is due.
    assert (bonus["into_401k"]["deferred"], bonus["into_401k"]["extra_federal_tax_and_fica"]) == (20_000, 470)
    assert (bonus["tax_saved_by_deferring"], bonus["take_home_given_up_by_deferring"]) == (4742.11, 15_257.89)
    assert "isn't in the CSV" in missing and "Exit code: 1" in missing


async def test_granted_tools_are_added_to_the_session_context(tmp_path: Path) -> None:
    async with connected(tmp_path) as remote:
        grants = SkillToolGrants(remote.skills, remote.tools)
        assert grants.grants("tax-planning") == ["take_home_pay", "retirement_contribution_cost"]
        skill = remote.skills.find("loan-analysis")
        assert skill is not None
        session = AgentSession(session_id="s")
        for granted, expected in (({}, []), ({"loan-analysis": {"digest": skill.digest}}, skill.tool_names)):
            context = SessionContext(input_messages=[])
            await grants.before_run(agent=None, session=session, context=context, state={"granted": granted})
            assert [tool.name for tool in context.tools] == expected


# --- The whole flow, with a scripted model ----------------------------------------------------------


class ScriptedClient(LocalHistoryOpenAIClient):
    """Plays the model: loads the tax skill, then calls a tool it grants. Records the tools it's offered."""

    offered: ClassVar[list[list[str]]] = []

    def _inner_get_response(self, *, messages: Sequence[Message], stream: bool, options: Mapping[str, Any], **kwargs):
        tools = [name for tool in options.get("tools") or [] if (name := getattr(tool, "name", None))]
        if "load_skill" not in tools:  # Not the main agent (memory extraction, for example).
            reply = ChatResponseUpdate(role="assistant", contents=[Content.from_text('{"add": []}')])
        else:
            type(self).offered.append(tools)
            done = {c.call_id for m in messages for c in m.contents if c.type == "function_result"}
            calls = [c for m in messages for c in m.contents if c.type == "function_call" and c.call_id in done]
            last = calls[-1].name if calls and messages[-1].role == "tool" else None
            if last == "load_skill":
                arguments = {"salary": 95_000}
                content = Content.from_function_call(f"c{len(calls)}", "take_home_pay", arguments=json.dumps(arguments))
            elif last == "take_home_pay":
                content = Content.from_text("Your take-home pay is $75,662.50, and a raise is taxed at 29.6%.")
            else:
                arguments = {"skill_name": "tax-planning"}
                content = Content.from_function_call(f"c{len(calls)}", "load_skill", arguments=json.dumps(arguments))
            reply = ChatResponseUpdate(role="assistant", contents=[content])

        async def updates() -> AsyncIterator[ChatResponseUpdate]:
            yield reply

        if stream:
            return self._build_response_stream(updates())

        async def response() -> ChatResponse:
            return ChatResponse(messages=[Message(role="assistant", contents=reply.contents)])

        return response()


async def test_a_skill_loads_without_asking_and_grants_its_tools_mid_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "not-used")  # The scripted client never calls OpenAI.
    monkeypatch.setattr(runtime_module, "create_client", lambda settings: ScriptedClient(model="scripted"))
    ScriptedClient.offered = []
    settings = replace(Settings(), data_dir=tmp_path / "data", workspace_dir=tmp_path / "workspace")
    skill_tools = ["take_home_pay", "retirement_contribution_cost"]  # In allowed-tools order.

    runtime = await Runtime.start(settings, create_server())
    sid = await runtime.create_session()
    await runtime.send(sid, "What's my take-home pay on $95,000?")
    live = await runtime.get(sid)
    await asyncio.wait_for(asyncio.shield(live.task), 30)
    state = await runtime.snapshot(live)
    # The skill's tools are hidden at first. Loading the skill doesn't ask, and grants them in the same turn.
    assert not set(skill_tools) & set(ScriptedClient.offered[0])
    assert state["error"] is None and state["pending"] == []
    assert set(skill_tools) <= set(ScriptedClient.offered[-2])  # Offered in the same turn, right after loading.
    assert "75662.5" in next(i["result"] for i in runtime.transcript(live) if i.get("name") == "take_home_pay")
    assert state["skill_grants"] == {"tax-planning": ["take_home_pay", "retirement_contribution_cost"]}
    # The Skills panel: SKILL.md and the tools are in context, the skill's other files aren't, and the
    # other skill is still only advertised.
    skills = {skill["name"]: skill for skill in state["skills"]}
    assert [(f["name"], f["state"]) for f in skills["tax-planning"]["files"]] == [
        ("SKILL.md", "in_context"),
        ("references/us-tax-2026.md", "available"),
        ("scripts/household_tax.py", "available"),
    ]
    assert [(t["name"], t["state"], t["uses"]) for t in skills["tax-planning"]["tools"]] == [
        ("take_home_pay", "in_context", 1),
        ("retirement_contribution_cost", "in_context", 0),
    ]
    assert {f["state"] for f in skills["loan-analysis"]["files"]} == {"available"}
    assert {t["state"] for t in skills["loan-analysis"]["tools"]} == {"hidden"}
    await runtime.shutdown()

    # After a restart, the session still has the tools.
    ScriptedClient.offered = []
    runtime = await Runtime.start(settings, create_server())
    await runtime.send(sid, "And again?")
    live = await runtime.get(sid)
    await asyncio.wait_for(asyncio.shield(live.task), 30)
    state = await runtime.snapshot(live)
    assert state["error"] is None and state["pending"] == []
    assert set(skill_tools) <= set(ScriptedClient.offered[0])
    await runtime.shutdown()


async def test_skills_panel_shows_what_was_read_and_what_compaction_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "not-used")
    settings = replace(Settings(), data_dir=tmp_path / "data", workspace_dir=tmp_path / "workspace")
    runtime = await Runtime.start(settings, create_server())
    live = await runtime.get(await runtime.create_session())

    def used(call_id: str, name: str, result: str, compacted: bool = False, **arguments: str) -> list[Message]:
        call = Content.from_function_call(call_id, name, arguments=json.dumps(arguments))
        reply = Message(role="tool", contents=[Content.from_function_result(call_id, result=result)])
        if compacted:
            reply.additional_properties["_excluded"] = True
        return [Message(role="assistant", contents=[call]), reply]

    live.session.state[runtime.harness.history.source_id] = {
        "messages": [
            *used("1", "load_skill", "# Loan analysis", skill_name="loan-analysis"),
            *used(
                "2",
                "read_skill_resource",
                "...",
                True,
                skill_name="loan-analysis",
                resource_name="references/lending-rules.md",
            ),
            *used(
                "3",
                "run_skill_script",
                "Error: Script 'x' not found.",
                skill_name="loan-analysis",
                script_name="scripts/payoff_plan.py",
            ),
        ]
    }
    skills = {skill["name"]: skill for skill in (await runtime.snapshot(live))["skills"]}
    files = {f["name"]: f["state"] for f in skills["loan-analysis"]["files"]}
    assert files == {
        "SKILL.md": "in_context",
        "references/lending-rules.md": "compacted",  # Read, then dropped by compaction.
        "scripts/payoff_plan.py": "available",  # A failed run doesn't count.
    }
    await runtime.shutdown()


class PlannedClient(LocalHistoryOpenAIClient):
    """Plays the model by following `plan`: one step per reply, across turns. A string step ends the turn."""

    plan: ClassVar[list[tuple[str, dict[str, Any]] | str]] = []

    def _inner_get_response(self, *, messages: Sequence[Message], stream: bool, options: Mapping[str, Any], **kwargs):
        tools = [name for tool in options.get("tools") or [] if (name := getattr(tool, "name", None))]
        if "load_skill" not in tools:  # Not the main agent (memory extraction, for example).
            content = Content.from_text('{"add": []}')
        else:
            calls = {c.call_id for m in messages for c in m.contents if c.type == "function_call"}
            # Each finished turn ended with a text reply.
            replies = sum(1 for m in messages if m.role == "assistant" and m.contents[0].type == "text")
            step = self.plan[len(calls) + replies]
            if isinstance(step, str):
                content = Content.from_text(step)
            else:
                name, arguments = step
                content = Content.from_function_call(f"p{len(calls)}", name, arguments=json.dumps(arguments))

        async def updates() -> AsyncIterator[ChatResponseUpdate]:
            yield ChatResponseUpdate(role="assistant", contents=[content])

        if stream:
            return self._build_response_stream(updates())

        async def response() -> ChatResponse:
            return ChatResponse(messages=[Message(role="assistant", contents=[content])])

        return response()


async def test_skills_load_and_their_scripts_run_without_asking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "not-used")
    monkeypatch.setattr(runtime_module, "create_client", lambda settings: PlannedClient(model="scripted"))
    settings = replace(Settings(), data_dir=tmp_path / "data", workspace_dir=tmp_path / "workspace")
    settings.workspace_dir.mkdir(parents=True)
    (settings.workspace_dir / "debts.csv").write_text((ROOT / "workspace" / "debts.csv").read_text())

    def script(budget: str) -> tuple[str, dict[str, Any]]:
        arguments = {"skill_name": "loan-analysis", "script_name": "scripts/payoff_plan.py"}
        return "run_skill_script", {**arguments, "args": ["debts.csv", budget, "both"]}

    PlannedClient.plan = [
        ("load_skill", {"skill_name": "tax-planning"}),
        "Loaded.",
        ("load_skill", {"skill_name": "loan-analysis"}),
        # The cross-domain question: what a $20,000 bonus is worth in a 401(k), and as an overpayment.
        ("retirement_contribution_cost", {"salary": 205_000, "contribution": 20_000}),
        (
            "amortization_schedule",
            {"principal": 420_000, "annual_rate_pct": 6.5, "term_years": 27, "lump_sum_payment": 15_200},
        ),
        script("600"),
        "Planned.",
        script("700"),
        "Planned again.",
    ]
    runtime = await Runtime.start(settings, create_server())
    sid = await runtime.create_session()
    live = await runtime.get(sid)

    async def turn(text: str) -> dict[str, Any]:
        await runtime.send(sid, text)
        await asyncio.wait_for(asyncio.shield(live.task), 30)
        return await runtime.snapshot(live)

    state = await turn("Load the tax skill.")
    assert state["error"] is None and state["pending"] == [] and state["rules"] == []

    # Loading a second skill and running its script don't ask either, and the load grants its tools.
    state = await turn("Plan my debts.")
    assert state["error"] is None and state["pending"] == []
    assert set(state["skill_grants"]) == {"tax-planning", "loan-analysis"}
    assert "skills_combined" in runtime.catalog.features  # Two skills in one session ticks off the tour item.
    results = {i["name"]: i["result"] for i in runtime.transcript(live) if i.get("kind") == "tool"}
    assert '"take_home_given_up": 15200.0' in results["retirement_contribution_cost"]
    assert '"interest_saved": 65745.74' in results["amortization_schedule"]

    state = await turn("And with 700 a month?")
    assert state["error"] is None and state["pending"] == []
    results = [i["result"] for i in runtime.transcript(live) if i.get("name") == "run_skill_script"]
    assert len(results) == 2 and all("avalanche" in result for result in results)
    await runtime.shutdown()


async def test_running_the_household_script_ticks_off_its_tour_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "not-used")
    monkeypatch.setattr(runtime_module, "create_client", lambda settings: PlannedClient(model="scripted"))
    settings = replace(Settings(), data_dir=tmp_path / "data", workspace_dir=tmp_path / "workspace")
    settings.workspace_dir.mkdir(parents=True)
    shutil.copy(ROOT / "workspace" / "household.csv", settings.workspace_dir)
    arguments = {"skill_name": "tax-planning", "script_name": "scripts/household_tax.py", "args": ["household.csv"]}
    PlannedClient.plan = [("load_skill", {"skill_name": "tax-planning"}), ("run_skill_script", arguments), "Done."]
    runtime = await Runtime.start(settings, create_server())
    sid = await runtime.create_session()
    live = await runtime.get(sid)
    await runtime.send(sid, "Work out our household's tax from household.csv.")
    await asyncio.wait_for(asyncio.shield(live.task), 30)
    result = next(i["result"] for i in runtime.transcript(live) if i.get("name") == "run_skill_script")
    assert '"best_filing_status": "married_joint"' in result
    assert "household_tax" in runtime.catalog.features
    await runtime.shutdown()


# --- OpenAI's server-side compaction, against a fake Responses API ----------------------------------


class FakeResponsesAPI:
    """Answers the OpenAI SDK's HTTP requests. Records each streamed request's body.

    The first streamed reply opens with a compaction item, as OpenAI's does once the input passes
    compact_threshold. Requests that aren't streamed come from long-term memory and get an empty answer.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: Any) -> Any:
        import httpx

        body = json.loads(request.content)
        if not body.get("stream"):
            changes = json.dumps({"add": [], "replace": [], "remove": []})
            return httpx.Response(200, json=self._response("resp_memory", [self._message("msg_memory", changes)]))
        self.requests.append(body)
        n = len(self.requests)
        compaction = {"type": "compaction", "id": f"cmp_{n}", "encrypted_content": f"encrypted-{n}"}
        message = self._message(f"msg_{n}", f"Reply {n}.")
        output = [compaction, message] if n == 1 else [message]
        events: list[dict[str, Any]] = [{"type": "response.created", "response": self._response(f"resp_{n}", [])}]
        for index, item in enumerate(output):
            if item["type"] == "message":
                opened = {**item, "content": [], "status": "in_progress"}
                events.append({"type": "response.output_item.added", "output_index": index, "item": opened})
                delta = {"item_id": item["id"], "output_index": index, "content_index": 0, "logprobs": []}
                events.append({"type": "response.output_text.delta", **delta, "delta": item["content"][0]["text"]})
            else:
                events.append({"type": "response.output_item.added", "output_index": index, "item": item})
            events.append({"type": "response.output_item.done", "output_index": index, "item": item})
        events.append({"type": "response.completed", "response": self._response(f"resp_{n}", output)})
        stream = "".join(
            f"event: {event['type']}\ndata: {json.dumps({**event, 'sequence_number': i})}\n\n"
            for i, event in enumerate(events)
        )
        return httpx.Response(200, content=stream.encode(), headers={"content-type": "text/event-stream"})

    @staticmethod
    def _message(item_id: str, text: str) -> dict[str, Any]:
        content = [{"type": "output_text", "text": text, "annotations": [], "logprobs": []}]
        return {"type": "message", "id": item_id, "role": "assistant", "status": "completed", "content": content}

    @staticmethod
    def _response(response_id: str, output: list[dict[str, Any]]) -> dict[str, Any]:
        usage = {
            "input_tokens": 100,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 10,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 110,
        }
        return {
            "id": response_id,
            "object": "response",
            "created_at": 1,
            "model": "gpt-test",
            "status": "completed" if output else "in_progress",
            "output": output,
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
            "usage": usage if output else None,
        }


async def test_openai_compaction_is_kept_sent_back_and_replaces_what_came_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from openai import AsyncOpenAI

    api = FakeResponsesAPI()
    monkeypatch.setenv("OPENAI_API_KEY", "not-used")

    def fake_client(settings: Settings) -> LocalHistoryOpenAIClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(api))
        return LocalHistoryOpenAIClient(model="gpt-test", async_client=AsyncOpenAI(api_key="x", http_client=http))

    monkeypatch.setattr(runtime_module, "create_client", fake_client)
    settings = replace(
        Settings(), data_dir=tmp_path / "data", workspace_dir=tmp_path / "workspace", compaction="openai"
    )
    runtime = await Runtime.start(settings, create_server())
    sid = await runtime.create_session()
    live = await runtime.get(sid)
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    live.subscribers.add(queue)
    for text in ("First question", "Second question"):
        await runtime.send(sid, text)
        await asyncio.wait_for(asyncio.shield(live.task), 30)
        assert live.error is None

    # The main agent asks OpenAI to compact once a request passes the input budget.
    first, second = api.requests
    assert first["context_management"] == [{"type": "compaction", "compact_threshold": settings.input_budget}]
    # The second request sends the instructions, then the compaction item in place of everything before it.
    assert second["input"][0]["role"] == "developer" and "instructions" not in second
    assert second["input"][1] == {"type": "compaction", "id": "cmp_1", "encrypted_content": "encrypted-1"}
    assert "First question" not in json.dumps(second["input"])
    assert "Second question" in json.dumps(second["input"])

    # The saved history keeps every message, and hides what the compaction item replaced.
    state = await runtime.snapshot(live)
    assert (state["compaction"], state["openai_compactions"], state["compacted"]) == ("openai", 1, 1)
    assert "compaction" in runtime.catalog.features
    transcript = [item["kind"] for item in runtime.transcript(live)]
    assert transcript == ["user", "compaction", "assistant", "user", "assistant"]
    events = [queue.get_nowait() for _ in range(queue.qsize())]
    statuses = [event["status"] for event in events if event["kind"] == "compaction"]
    assert statuses[0] == "compacting" and statuses[-1] == "compacted"
    await runtime.shutdown()

    # The compaction item survives a restart: the session store saves it with the message.
    api.requests.clear()
    runtime = await Runtime.start(settings, create_server())
    await runtime.send(sid, "Third question")
    live = await runtime.get(sid)
    await asyncio.wait_for(asyncio.shield(live.task), 30)
    assert live.error is None
    sent = json.dumps(api.requests[0]["input"])
    assert '"encrypted_content": "encrypted-1"' in sent and "First question" not in sent
    await runtime.shutdown()


# --- Prompt caching: each request extends the one before it -----------------------------------------


class PlannedResponsesAPI(FakeResponsesAPI):
    """Plays the main agent from `plan` (one step per reply; a string ends the turn) and records its requests."""

    def __init__(self, plan: list[Any]) -> None:
        super().__init__()
        self.plan = plan

    def __call__(self, request: Any) -> Any:
        import httpx

        body = json.loads(request.content)
        if not body.get("stream") or "load_skill" not in [t.get("name") for t in body.get("tools") or []]:
            changes = json.dumps({"add": ["The user is single."], "replace": [], "remove": []})
            return httpx.Response(200, json=self._response("resp_memory", [self._message("msg_memory", changes)]))
        self.requests.append(body)
        n = len(self.requests)
        step = self.plan[n - 1]
        if isinstance(step, str):
            item = self._message(f"msg_{n}", step)
            opened = {**item, "content": [], "status": "in_progress"}
            delta = {"item_id": item["id"], "output_index": 0, "content_index": 0, "logprobs": []}
            middle = [
                {"type": "response.output_item.added", "output_index": 0, "item": opened},
                {"type": "response.output_text.delta", **delta, "delta": step},
            ]
        else:
            name, arguments = step
            item = {
                "type": "function_call",
                "id": f"fc_{n}",
                "call_id": f"call_{n}",
                "name": name,
                "arguments": json.dumps(arguments),
                "status": "completed",
            }
            arguments_delta = {"item_id": item["id"], "output_index": 0, "delta": item["arguments"]}
            middle = [
                {"type": "response.output_item.added", "output_index": 0, "item": {**item, "arguments": ""}},
                {"type": "response.function_call_arguments.delta", **arguments_delta},
            ]
        events = [
            {"type": "response.created", "response": self._response(f"resp_{n}", [])},
            *middle,
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": self._response(f"resp_{n}", [item])},
        ]
        stream = "".join(
            f"event: {event['type']}\ndata: {json.dumps({**event, 'sequence_number': i})}\n\n"
            for i, event in enumerate(events)
        )
        return httpx.Response(200, content=stream.encode(), headers={"content-type": "text/event-stream"})


async def test_requests_are_laid_out_for_the_prompt_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from openai import AsyncOpenAI

    api = PlannedResponsesAPI(
        [
            ("load_skill", {"skill_name": "tax-planning"}),
            ("take_home_pay", {"salary": 95_000}),
            "Your take-home pay is $75,662.50.",
            ("retirement_contribution_cost", {"salary": 95_000, "contribution": 10_000}),
            ("load_skill", {"skill_name": "loan-analysis"}),
            "Done.",
        ]
    )
    monkeypatch.setenv("OPENAI_API_KEY", "not-used")

    def fake_client(settings: Settings) -> LocalHistoryOpenAIClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(api))
        return LocalHistoryOpenAIClient(model="gpt-test", async_client=AsyncOpenAI(api_key="x", http_client=http))

    monkeypatch.setattr(runtime_module, "create_client", fake_client)
    settings = replace(Settings(), data_dir=tmp_path / "data", workspace_dir=tmp_path / "workspace")
    runtime = await Runtime.start(settings, create_server())
    sid = await runtime.create_session()
    live = await runtime.get(sid)
    for text in ("What's my take-home pay on $95,000?", "And the cost of a $10,000 401(k) contribution?"):
        await runtime.send(sid, text)
        await asyncio.wait_for(asyncio.shield(live.task), 30)
        assert live.error is None
    await runtime.shutdown()

    def has_breakpoint(item: dict[str, Any]) -> bool:
        return '"prompt_cache_breakpoint": {"mode": "explicit"}' in json.dumps(item)

    def stable(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Without the per-run context at the end (todo list, facts), which isn't sent again."""
        end = len(items)
        while end and items[end - 1].get("role") == "user" and not has_breakpoint(items[end - 1]):
            end -= 1
        return items[:end]

    requests = api.requests
    assert len(requests) == 6
    for body in requests:
        # The instructions lead the input, so they're cached, and every session shares them.
        assert "instructions" not in body and body["prompt_cache_key"] == "harness-lab:local-user"
        assert body["input"][0]["role"] == "developer" and has_breakpoint(body["input"][0])
        # The tool list never changes: granted skill tools are declared where the skill was loaded.
        assert [t["name"] for t in body["tools"]] == [t["name"] for t in requests[0]["tools"]]
        assert not {"take_home_pay", "loan_payment"} & {t["name"] for t in body["tools"]}
        # Every user message and tool result is a breakpoint; per-run context comes after them.
        for item in stable(body["input"])[1:]:
            if item.get("type") == "function_call_output" or item.get("role") == "user":
                assert has_breakpoint(item), item
    # Each request extends the one before it, so it can reuse its whole cached prefix.
    for before, after in itertools.pairwise(requests):
        assert after["input"][: len(stable(before["input"]))] == stable(before["input"])
    # Each skill's tools are declared right after its load_skill result.
    items = requests[-1]["input"]
    loads = [i for i, item in enumerate(items) if item.get("type") == "function_call" and item["name"] == "load_skill"]
    declared = [
        (i, [t["name"] for t in item["tools"]]) for i, item in enumerate(items) if item["type"] == "additional_tools"
    ]
    assert declared == [
        (loads[0] + 2, ["take_home_pay", "retirement_contribution_cost"]),
        (loads[1] + 2, ["loan_payment", "amortization_schedule", "compare_loans"]),
    ]


async def test_a_chart_is_drawn_saved_served_and_deleted_with_its_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from openai import AsyncOpenAI

    from harness_lab.server import create_app

    chart = {
        "type": "column", "title": "North pulled ahead in March", "categories": ["Jan", "Feb", "Mar"],
        "series": [{"name": "North", "values": [10800, 12240, 14510]}, {"name": "South", "values": [11350, 10520, 9380]}],
        "format": {"unit": "currency"},
    }
    api = PlannedResponsesAPI(
        [("load_skill", {"skill_name": "data-visualization"}), ("render_chart", chart), "North pulled ahead in March."]
    )
    monkeypatch.setenv("OPENAI_API_KEY", "not-used")

    def fake_client(settings: Settings) -> LocalHistoryOpenAIClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(api))
        return LocalHistoryOpenAIClient(model="gpt-test", async_client=AsyncOpenAI(api_key="x", http_client=http))

    monkeypatch.setattr(runtime_module, "create_client", fake_client)
    settings = replace(Settings(), data_dir=tmp_path / "data", workspace_dir=tmp_path / "workspace")
    runtime = await Runtime.start(settings, create_server())
    sid = await runtime.create_session()
    live = await runtime.get(sid)
    await runtime.send(sid, "Chart North against South.")
    await asyncio.wait_for(asyncio.shield(live.task), 30)
    assert live.error is None

    # The tools are hidden until the skill is loaded, then declared where it was loaded (prompt_cache.py).
    tool_names = lambda body: json.dumps(body)
    assert "render_chart" not in tool_names(api.requests[0])
    assert any(item.get("type") == "additional_tools" and [t["name"] for t in item["tools"]] == ["render_chart", "show_svg"]
               for item in api.requests[1]["input"])
    (call,) = [item for item in runtime.transcript(live) if item["kind"] == "tool" and item["name"] == "render_chart"]
    assert call["result"] == (
        "Shown to the user as 01-north-pulled-ahead-in-march.svg (960x540). The user can download it as SVG or PNG.\n"
        "Don't repeat its numbers in full in your reply: point out what it shows."
    )
    # The server's tool returned the SVG as an image. The harness saved it, and the model only got the note.
    (output,) = [item for item in api.requests[2]["input"] if item.get("type") == "function_call_output"
                 and "Shown to the user" in json.dumps(item)]
    assert "<svg" not in json.dumps(output) and "image/svg" not in json.dumps(output)
    assert {"skill_tools", "visuals"} <= runtime.catalog.features

    app = create_app(settings)
    app.state.runtime = runtime
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as http:
        response = await http.get(f"/api/sessions/{sid}/visuals/01-north-pulled-ahead-in-march.svg")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("image/svg+xml")
        assert response.headers["content-security-policy"].startswith("default-src 'none'")
        assert 'filename="north-pulled-ahead-in-march.svg"' in response.headers["content-disposition"]
        assert response.text.startswith('<svg xmlns="http://www.w3.org/2000/svg" width="960" height="540"')
        for bad in ("02-missing.svg", "..%2F..%2Fcatalog.json"):
            assert (await http.get(f"/api/sessions/{sid}/visuals/{bad}")).status_code == 404

    await runtime.delete_session(sid)
    assert not (settings.data_dir / "visuals" / sid).exists()
    await runtime.shutdown()
