# Harness Lab

A reference app for the [Microsoft Agent Framework harness](https://learn.microsoft.com/en-us/agent-framework/agents/harness)
in Python, using OpenAI. You chat with an agent in your browser while the page shows what the harness
is doing: todos, memory, approvals, background agents, context use and traces.

The agent's instructions, its skills and the tools those skills use come from a separate MCP server,
[`lab_mcp_server`](lab_mcp_server/), using the [MCP skills extension](https://modelcontextprotocol.io/seps/2640-skills-extension)
(SEP-2640). See [Skills from an MCP server](#skills-from-an-mcp-server).

Built and tested with `agent-framework-core` 1.26.0, `agent-framework-openai` 1.18.2 and `gpt-6.2-sol`.

## Run it

You need Python 3.13 or later and an OpenAI API key. Install the dependencies into a virtual environment,
set your key, then start the two servers.

### Install

Run these from the repository's folder. `requirements.txt` pins every dependency to a tested version.

On Windows, install Python 3.13 or later from [python.org](https://www.python.org/downloads/) (or
`winget install Python.Python.3.13`), then in PowerShell:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell refuses to run `Activate.ps1`, allow local scripts once with
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, then try again. In Command Prompt, activate with
`.venv\Scripts\activate.bat` instead.

On macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Activate the environment in each new terminal you start the app from. To run the tests too, also run
`python -m pip install -r requirements-dev.txt`.

### Set your OpenAI key

On Windows, for the current PowerShell window:

```powershell
$env:OPENAI_API_KEY = "sk-..."
```

To keep it for every new window, run `setx OPENAI_API_KEY "sk-..."` once, then open a new window.
`setx` doesn't change windows that are already open. On macOS or Linux: `export OPENAI_API_KEY=sk-...`.

### Start the app

Start the MCP server first, in its own terminal. The harness reads its instructions from it at startup,
and won't start without it. Then start the harness in a second terminal. Activate the environment in both.

```bash
python -m lab_mcp_server         # the MCP server, on http://127.0.0.1:8001/mcp
python -m harness_lab            # then open http://127.0.0.1:8000
python -m harness_lab --shell    # also lets the agent request shell commands
```

The MCP server reads its skills and instructions when it starts, so restart it after editing them, then
restart the harness.

If OpenAI rejects a key you have just changed, start the app from a **new** terminal. Terminals and
editors that were already open keep the old value.

## Try it

A new session opens on a welcome screen. It shows what the MCP server offers (its address, its skills and
the tools each one unlocks), what else the harness does, and a few prompts to try. It's replaced by the
conversation as soon as you send a message.

Work down the **Feature tour** on the left. Choosing a feature loads a prompt, or shows instructions.
Each one is ticked off only when the harness really uses it, so ordinary prompts tick off features too.
The model decides which tools to call, so you may occasionally need to ask again.

A good first run:

1. **Skills from the MCP server**: the agent loads `loan-analysis`, which unlocks the skill's tools, and runs
   its script. Neither asks for approval.
2. **Tool approvals**: ask it to publish a report. With that approval waiting, stop the harness (Ctrl+C), start
   it again and reload the page. Then approve it.
3. **Long-term memory**: mention a preference in passing, then start a new session and ask about it.
4. **Presentation-ready charts**: ask for slide-ready charts of `sales.csv`, then download one as a PNG.

**View saved session state** (bottom right) shows everything the harness saves, grouped by feature.

## Features

Start with [`harness_lab/agent.py`](harness_lab/agent.py), which sets up the whole harness in one
`create_harness_agent(...)` call.

| Feature | In the harness | How this app uses it |
|---|---|---|
| Todos | On by default | Live list, saved with the session |
| Plan and execute modes | On by default | **Turned off** with `disable_mode=True`. The agent always works through its todos on its own, and only waits when you ask it to or it needs an answer |
| Session memory | On by default | Files that belong to one session |
| Tool approvals | On by default | Approve once, always, or only for the same arguments; decline; revoke |
| Web search | On by default if the client supports it | Replaced by a `web_search` tool that runs OpenAI's hosted search in its own request (see item 11 below) |
| Message injection | Always on | Send a message while the agent is working |
| OpenTelemetry | On by default, but needs a tracer provider | Spans appear in the Trace panel |
| Compaction | On once both token limits are set | Context meter and compacted message count. `--compaction openai` turns it off and has OpenAI compact instead (see below) |
| Skills | Opt-in | Served by the MCP server: `loan-analysis` and `tax-planning`, each with a reference file, a script and tools of its own, and `data-visualization`, whose design guidance unlocks two drawing tools that run in the harness |
| File access | Opt-in, experimental | The shared `workspace/` folder |
| Background agents | Opt-in, experimental | `Researcher` and `Critic` |
| Automatic loop | Opt-in, experimental | Continues while the agent is completing its todos (up to 5 runs) |
| Shell | Opt-in, pre-release package | Needs `--shell`; every new command needs approval |
| Saved sessions | `FileSessionStore`, a separate experimental API | Create, rename, delete, and resume after a restart |
| Long-term memory | **Custom**, not built in | A `ContextProvider` that saves facts from what you say, sends them with each request, and lets the agent search them (see below) |
| Tools granted by skills | **Custom**, not built in | A skill's `allowed-tools` keeps the server's tools hidden until the skill is loaded. The **Skills from MCP** panel shows what's in context (see below) |
| Today's date | **Custom**, not built in | A tiny `ContextProvider` that adds the date to every agent's instructions on each run, including background agents and web search |
| Thinking | **Custom**, not built in | Asks OpenAI for reasoning summaries and shows each reasoning step as it streams: a collapsed "Thinking…" row whose header shows the latest heading, then "Thought for Ns", expandable to the full summary and placed between the tool calls it led to. The app keeps its own copy in session state, because the saved history keeps only a summary's last paragraph |
| Visuals | **Custom**, not built in | Charts, diagrams and infographics shown in the conversation as images you can save or download as SVG or PNG (see below) |
| Prompt caching | **Custom** layout of each request | Instructions, per-run context, skill tools and cache breakpoints are arranged so each model call extends the one before and OpenAI can reuse its cache (see below). The Context panel shows how much of each call came from the cache |
| Working steps | **Custom**, UI only | Each turn's thinking, tool calls and interim text collapse into one row ("Used 6 tools · thought for 9s"), whose header shows the current step while the agent works. The agent's latest text stays in full below it until it writes something new, and its final answer stays out. Text the model labels `commentary` (OpenAI's message `phase`, which the framework ignores) is shown as interim from the first word, and the label is sent back with later requests, as OpenAI recommends |

### Skills from an MCP server

[`lab_mcp_server`](lab_mcp_server/server.py) is an ordinary MCP server (MCP Python SDK 2, Streamable HTTP). It offers:

| What | How | Used for |
|---|---|---|
| `harness://instructions/agent` | A resource | The agent's instructions. The harness reads it once at startup. They used to be `AGENT_INSTRUCTIONS` in `agent.py` |
| Three skills | The `io.modelcontextprotocol/skills` extension: `skills/list`, `skills/get`, and a `skill://<name>/<path>` resource per file | `loan-analysis` (borrowing and debt), `tax-planning` (US federal income tax, FICA and 401(k)s, 2026) and `data-visualization` (see [Visuals](#visuals)) |
| Seven tools | Ordinary MCP tools, marked read-only | `loan_payment`, `amortization_schedule`, `compare_loans`, `take_home_pay`, `retirement_contribution_cost`, and the visual tools `render_chart` and `show_svg`, which return an SVG image |

Each skill has a `SKILL.md`, a reference file under `references/`, and a script under `scripts/`. The
scripts work on files in your workspace (`debts.csv` and `household.csv`), so they run on your machine and
the files never reach the server. The tools work only on values the agent passes them (arithmetic, or
drawing a chart), so they run on the server.

The two domains meet in one question: should a bonus go into a 401(k) or towards the mortgage? The tax
skill's script prices the bonus both ways on the household's own return (`--bonus Alex=20000`), and the
loan skill works out what the cash it would leave saves as a mortgage overpayment (`amortization_schedule`
with `lump_sum_payment`). Each
`SKILL.md` and reference file tells the agent to load the other skill for that comparison, and the tour's
**Two skills, one answer** item is ticked off once a session has loaded both. The tax figures are US federal
figures for 2026 (IRS Rev. Proc. 2025-32); they're for demonstration, not advice.

**Tools or the script.** The tax skill's tools cover one person's wages: take-home pay, the rate on a raise,
and traditional or Roth 401(k). Its script, `household_tax.py`, works out a household's whole federal return
from `household.csv`, which the tools can't: filing jointly against separately (including the rule that if
one spouse itemizes, both must), itemized or standard deductions, capital gains and qualified dividends at
their own rates, the Net Investment Income Tax and the child tax credit. It then prices each way to pay less
(maxing a 401(k), 0% gain harvesting, bunching donations) by working the return out again with the change
made. With `--bonus PERSON=AMOUNT` it also prices a bonus taken as cash against deferred into the 401(k):
for a household, that answer depends on the whole return, so the single-earner tool can't give it. `SKILL.md` sends every household, investment-income or deduction question to the script. Two tour items
use it: **Two skills, one answer** (the household's bonus against its mortgage) and **A skill's script on
your data** (the household's whole return), which is ticked off once the script has run.

**How the harness reads skills** ([`remote_skills.py`](harness_lab/remote_skills.py)):

1. **Discovery.** `skills/list` returns each skill's frontmatter and every file in it, with a SHA-256 digest
   and size. Only the names and descriptions go into the agent's instructions.
2. **Loading.** `load_skill` reads `SKILL.md` with `resources/read`, checks it against its digest, and
   checks that its frontmatter matches what `skills/list` said. Either mismatch stops the skill loading.
3. **Resources and scripts.** `read_skill_resource` and `run_skill_script` only accept files the server
   listed, so a name can't point outside the skill. Each file is checked against its digest every time.
   A script's source is piped to `python -I -` in the workspace, so nothing is written to disk.
4. **Tools.** Each skill's `allowed-tools` frontmatter lists the server tools it uses. The agent can't see
   those tools until it loads the skill. Then they're added to the turn that's running, from its next
   model call, and to every later turn in the session, including after a restart.

The **Skills from MCP** panel shows this happening. For each skill it marks what's in the agent's context:
the name and description (always), `SKILL.md` (once loaded), each reference file (once read), each script's
output (once run), and the skill's tools (hidden until it's loaded). Items show a rough token size and
anything compaction has since dropped. Whatever just arrived is briefly highlighted.

**No approvals for skills.** `load_skill`, `read_skill_resource` and `run_skill_script` never ask. The
harness's `SkillsProvider` is created with `disable_load_skill_approval`, `disable_read_skill_resource_approval`
and `disable_run_skill_script_approval`, so these calls aren't approval requests at all. The SEP says a remote
server's `allowed-tools` asks for more access, which a client may want the user to approve. This app trusts its
own server instead: loading a skill grants its tools for the session, tied to that `SKILL.md` digest, so if the
skill changes on the server its tools are hidden again until it's loaded again. The granted tools run without
asking because the server marks them read-only. A tool without that mark would still ask each time. A script
still can't be anything but a file the server listed and whose digest matches, but it runs on your machine.

### Visuals

Ask for a chart, a diagram or anything for a presentation, and the agent loads the `data-visualization`
skill. Its `SKILL.md` and two reference files carry the design guidance: choosing a chart from the message
it has to carry, writing the title as the takeaway, emphasizing the one item that matters, and a design
system (palette, type scale, spacing, marks) with recipes for diagrams. Its `allowed-tools` grants two
server tools ([`lab_mcp_server/visuals.py`](lab_mcp_server/visuals.py)):

- **`render_chart`** draws a chart from data: column, bar, line, area, scatter, waterfall, segmented (part
  to whole) and KPI tiles, in light or dark. The model chooses the form and writes the words;
  [`charts.py`](lab_mcp_server/charts.py) does the geometry, so axes, ticks, label placement, legends and
  spacing are right every time. It follows the design rules in the skill: one colorblind-checked palette in
  a fixed order, thin marks rounded at the data end, hairline grids, labels only where they help, and text
  in ink colors only.
- **`show_svg`** shows an SVG the model wrote, for diagrams, timelines, comparisons and chart forms
  `render_chart` doesn't draw. The SVG is sanitized (no scripts, HTML or external links), then checked for
  text that runs off the canvas, overlapping text, type too small to read and a missing background. The
  model can't see the image, so the problems found go back to it in the tool result, to fix.

Each tool returns its visual as an SVG image, with a note for the model. The harness
([`visuals.py`](harness_lab/visuals.py)) takes the image out of the result before the model sees it, so the
SVG never fills the context: the model gets the note and the file name. The visual is saved to
`data/visuals/<session>/` and shown in the conversation as an image. Right-click
it to save it, or use **PNG** (drawn at twice its size, so it stays sharp on a slide), **SVG** or
**Open**. Visuals are deleted with their session.

### Sessions and memory

| What | Lasts for | Stored in |
|---|---|---|
| Conversation, todos, approvals, background task records, tools granted by skills | One session | `data/sessions/` |
| Session memory (notes) | One session; deleted with it | `data/session-memory/<session>/` |
| Visuals | One session; deleted with it | `data/visuals/<session>/` |
| Long-term memory (facts about you) | All sessions for a user | `data/long-term-memory/` |
| Workspace files | Shared by all sessions | `workspace/` |

### Compaction: local or OpenAI

Both work towards the same budget: `--context-window` minus `HARNESS_MAX_OUTPUT_TOKENS` tokens of input.

**Local, the default**, is the framework's `ContextWindowCompactionStrategy`. It runs before every model call
and again after each run, and never calls a model, so it's fast. Tokens are estimated at four characters each.
Past half the budget, it replaces older tool calls with a short `[Tool results: …]` message, keeping the last
four as they are. Past 80%, it drops the oldest messages until the input is back near half the budget. Dropped
messages are gone from the model's view, with no summary.

**OpenAI** (`--compaction openai`) sends `context_management` with each request, so OpenAI compacts the
input itself once it passes the budget. The model writes the summary, so it keeps more of what matters. In
return, each compaction is an extra model pass, the summary is encrypted, so the app can't show it, and it
only works with OpenAI. The framework's OpenAI client drops the `compaction` item it returns, so
[`openai_compaction.py`](harness_lab/openai_compaction.py) keeps it with the message, sends it back in place
of everything before it, and hides the messages it replaced. The work row shows "Compacted the conversation".
The framework's compaction is off in this mode, because each would drop messages the other relies on.

Either way, compacted messages stay in the saved session, marked as excluded, and the Context panel counts them.
Its meter measures the last model call's input against the budget, green for the part read from the prompt
cache and red for the rest, with a tick wherever compaction acts.

### Prompt caching

OpenAI caches the start of each request, and a later request that begins the same way pays a tenth of
the price for that part (less on some models) and gets a faster first token. An agent sends the whole
conversation on every model call, so what matters is that each request *extends* the one before it.
Anything that changes earlier costs everything after it. [`prompt_cache.py`](harness_lab/prompt_cache.py)
lays out every request to keep it that way, following OpenAI's
[prompt caching guide](https://developers.openai.com/api/docs/guides/prompt-caching):

- **Instructions are the first `developer` message, not the `instructions` field.** From GPT-6.2, OpenAI
  puts top-level instructions after the input and never caches them, so the harness's ~2,000 tokens of
  instructions were billed in full on every call.
- **Per-run context goes last.** The todo list and remembered facts are rebuilt for each run and only sent
  with its first model call. They used to sit before the user's newest message, so the next call couldn't
  reuse the cache past them.
- **A skill's tools are declared where it was loaded**, in an `additional_tools` item after the `load_skill`
  result. Adding them to `tools`, which comes first, made every later call miss the cache from the start.
  The `tools` list now never changes.
- **Explicit cache breakpoints** on the instructions, on each user message and on each tool result, as in the
  guide's agent example. OpenAI only writes the cache at breakpoints, and its automatic one now lands on the
  per-run context at the end. The one on the instructions lets a new session reuse them too.
- **A stable `prompt_cache_key`** per user, `harness-lab:<user id>`.

On a scripted four-turn session that loads both skills, a simulation of OpenAI's caching rules put the share
of input read from the cache at 85%, up from 67% (53% on GPT-6.2 and later). The test
`test_requests_are_laid_out_for_the_prompt_cache` checks the layout. Compaction still changes the prefix,
by design, so the call after one reads less from the cache.

Breakpoints and `additional_tools` need GPT-5.6 or later. For an older model, set `HARNESS_PROMPT_CACHE=basic`,
which keeps only the ordering.

### How long-term memory works

[`long_term_memory.py`](harness_lab/long_term_memory.py) is a custom `ContextProvider`, the same way you'd extend
the harness yourself.

- **Saving.** After each run, its `after_run` hook makes one extra model call. The call sees your new
  messages and the saved facts, and returns facts to add, update or remove. It only saves facts that would
  still help months later in an unrelated conversation: who you are, how you like answers, lasting needs and
  goals. Ideas, opinions and one-off requests aren't saved. "I've moved to York" updates "lives in Leeds"
  instead of adding a second fact, and when you mention a topic that two saved facts both cover, it keeps the
  more detailed one. "Remember that…" and "forget that…" work the same way. The call also sees the last few
  messages before yours, only to work out what "that" refers to. On a vague request, it removes at most one
  fact, or nothing if it's unclear which.
- **One writer.** Only this step changes facts (plus ✕ in the sidebar). The agent can't save or remove them
  itself: when it could, it once saved "strongly prefers Mac" alongside the extracted "generally prefers Mac",
  and the extraction step then treated the topic as handled. Facts are saved when the run finishes, so a turn
  that fails or that you stop saves nothing, and messages you send while the agent is working aren't read.
- **Only your own words are read for facts.** Extraction ignores tool results, files, web pages and the
  loop's reminders, so they can't plant facts. The recent messages it sees include the agent's replies, but
  it's told never to take facts from them. Anything you paste into a message does count as yours.
- **Sending.** Before each run, `before_run` adds the saved facts as a user message, newest first, up to a
  budget of about 1,500 tokens (roughly 100 facts at about 13 tokens each). They aren't saved into the
  conversation. If some don't fit, the message says so, and the agent can search them with `recall_facts`.
- **Searching.** `recall_facts` ranks every fact by meaning against the agent's search, using OpenAI
  embeddings. This is the only place embeddings are used, so the ~0.25 s call only happens when the agent
  decides to search.
- **Seeing it.** In the sidebar, ● marks the facts sent with the last request, and each fact says whether it
  was saved automatically or because you asked.
- **Cost.** Each message adds one small model call to extract facts, and the facts add up to the budget to
  every model call. The Context panel doesn't include the extraction call or searches.

Embeddings are cached in memory and in a compact `.vectors` file next to the facts (about 6 MB for 1,000 facts),
so each fact is only embedded once. Ranking is a simple comparison in Python, about 90 ms for 1,000 facts.
For many more, use a vector database.

Session titles and tour progress are in `data/catalog.json`. Published reports go to `data/outbox/`.
Background agents that are still running can't survive a restart.

## Things to know when building your own

These all came up while building this app against the real API.

1. **Set `store=False` to keep sessions local.** `OpenAIChatClient` stores conversations on OpenAI's
   servers by default. The harness then skips loading local history and only logs a warning.
2. **Repair history after stopping a turn.** Stopping mid-tool saves a tool call with no result. OpenAI then
   rejects every later request with `400 No tool output found`. See `_repair_history` in `runtime.py`.
3. **Turning off modes affects the loop.** With `disable_mode=True`, the framework reports every session as being
   in `"plan"` mode, the first built-in mode. `todos_remaining(looping_modes=["execute"])` then quietly stops
   the loop from ever running, so leave `looping_modes` out. The built-in execute-mode instructions also go,
   so `AGENT_INSTRUCTIONS` says how to work through todos and when to stop and wait.
4. **Streamed token usage is cumulative within a turn.** It doesn't show how full the context is. Measure
   each model call with chat middleware, and attach to the stream itself: hooks added to
   `stream_result_hooks` from custom middleware never ran here. See `ContextMeter` in `telemetry.py`.
5. **Check `merge_mode` when streaming.** `"replace"` means the new value replaces the earlier pieces.
   Adding it to them duplicates the content.
6. **The loop adds messages with the user role.** Filter them out of your transcript, or they look like
   the user's own messages.
7. **OpenAI errors are wrapped.** Look through `__cause__` to find errors such as a rejected API key.
8. **Finished shell commands can't be saved by `FileSessionStore`** with `agent-framework-tools` 1.0.0b261112.
   The output is a subclass of `str`, and the store only accepts plain `str`. Don't follow the error's advice to
   use `register_state_type()`: the text comes back as a dict. See `SavableShellTool` in `agent.py`.
9. **OpenAI's native shell calls don't survive a restart with `store=False`.** To replay one, the client needs
   OpenAI's original response object, which isn't saved. The next message then fails with `Stateless replay
   cannot reconstruct shell_call`. This app declares the shell as a normal function instead, and approvals
   work the same way. See `LocalHistoryOpenAIClient` in `agent.py`.
10. **`todos_remaining()` can't tell unfinished work from waiting for the user.** Todos carry over between
    requests, so the loop can tell an agent to continue when it's waiting for your approval, or when it has
    answered something unrelated while old todos are open. That reminder has the user role. This app only
    loops if the last run called `todos_complete`. It may stop early if a run doesn't complete a todo, including the part of a run after an
    approval. If so, ask the agent to continue. See `_should_loop` in `agent.py`.
11. **Hosted web search doesn't work well with `store=False` and other tools.** The client doesn't send past
    searches back to OpenAI. After its next tool call, the agent can't see what it found, so it may repeat the search
    (one session had 8 nearly identical searches) or cite sources with raw markers, such as `citeturn1search4`,
    that have no link. This app runs hosted search in its own request, inside an ordinary function tool, so the
    findings and links are saved and sent back. Each search adds a separate request, which the Context panel's
    totals don't include. See `make_web_search` in `tools.py`.
12. **Don't start new work on `MemoryContextProvider`.** It's deprecated and due for removal after
   31 December 2026. `FileMemoryProvider` replaces it, but doesn't extract memories automatically.
13. **Don't name skills or background agents in your instructions.** The harness already lists each one with
    the `description` from its SKILL.md or `Agent(...)`, so a good description is what makes the agent use it.
    Without any mention in the instructions, the agent loaded the app's earlier sales skill in 9 of 9 sales questions,
    and chose `Researcher` and `Critic` correctly in 3 of 3 runs.
14. **Embedding similarity is a poor way to choose which memories to send.** It measures whether two texts are
    about the same thing, not whether a fact matters. Ranking 11 facts against 5 messages, only 1 of the 5 facts
    that mattered made the top 5. "Vegetarian" came 9th for "Suggest somewhere to eat tonight", and "favourite
    colour is teal" came 7th for "What is my favourite colour?". Sending every fact costs about 13 tokens each
    and no extra wait, and the model judges relevance better. This app only uses embeddings when the agent searches.
15. **Tell agents the date, including background agents.** Models only know when their training data ends, so
    without it they guess. Searches for "the latest release" included made-up dates such as "August 2026". A
    saved fact would go out of date, so `CurrentDateProvider` adds it fresh on every run. It adds the date but
    not the time: instructions come first in the prompt, and text that changed on every run would stop OpenAI
    caching the rest. Background agents and the web-search helper are separate agents, so each needs it too.
16. **Test what your memory extraction saves, with labelled examples.** The first prompt here asked for
    "preferences, background, goals and constraints", and saved an idea the user was exploring (AR navigation
    arrows), an opinion ("remote work is overrated") and a role-play request ("pirate voice"). Scoring it on 39
    labelled messages, three runs each, it got 107 of 117 right. The current prompt asks whether a fact would
    still help months later in an unrelated conversation, lists what doesn't count, and gives a few examples.
    It got 117 of 117, including the 15 messages written after it. Keep your test messages out of the
    prompt's examples, or the score means little. A later rule to keep one fact per thing tidied 12 of 12
    duplicate runs (from 0), without merging similar facts such as where the user lives and works. It still
    misses about 1 in 15, and once in 25 tries it kept the less detailed fact.
17. **Give memory extraction the conversation, and be careful with removals.** The extraction call only saw the
    user's latest message, so "you can forget that memory tbh" pointed at nothing, and it removed every saved fact
    in 10 of 10 tries. With the last few messages as context, it removed only the right fact in 10 of 10.
    Without context, such as at the start of a session, it still wiped everything in about 1 in 8 tries, until
    the prompt said to remove at most one fact unless the user names each one or asks to forget everything.
    That version passed 165 of 165 labelled cases, and removed nothing in 45 vague requests with no context.

18. **Agent Framework's `MCPSkillsSource` reads an older draft of the skills extension.** It reads a
    `skill://index.json` resource. The final SEP-2640 replaced that with the `skills/list` and `skills/get`
    methods, declared under `capabilities.extensions["io.modelcontextprotocol/skills"]`, with a digest for
    every file. `MCPSkillsSource` also never runs MCP-served scripts. This app implements the final version as
    its own `SkillsSource` (`RemoteSkillsSource`), which plugs into `SkillsProvider` unchanged. Neither the
    MCP Python SDK nor the framework has the extension built in, so the server adds it with the SDK's
    `Extension` API (see `skills_extension.py`).
19. **Send custom MCP methods with a typed request.** `client.session.send_request(Request(method=..., params={...}))`
    quietly drops the params, because the generic `Request` doesn't declare them. Subclass `Request` with a
    params model, as the SDK does for its own methods. See `ListSkillsRequest`.
20. **Approval rules run after the run ends, and only see the function call.** The harness checks
    `auto_approval_rules` once the inner run has finished, after every context provider's `after_run`. A
    rule that needs session state can't clean it up in `after_run`. To stop a tool asking altogether, opt it out
    instead, as this app does for the skill tools: a tool with `approval_mode="never_require"` never becomes
    an approval request, so no rule sees it.
21. **Close an MCP client in the task that opened it.** The client uses anyio cancel scopes, so closing it from
    another task fails. pytest-asyncio tears async fixtures down in a different task, so the tests open the
    connection inside each test instead. The web server opens and closes it in the same lifespan.
22. **Tools can be added in the middle of a turn.** A function middleware added by a context provider sees
    `load_skill` finish and calls `context.add_tools(...)`. The model sees the tools from its next call in
    the same turn. Tools added that way only last for the turn, so the provider also adds them in
    `before_run` for later turns.
23. **The framework drops OpenAI's compaction items.** `context_management` passes straight through to OpenAI,
    but the client doesn't parse the `compaction` item that comes back. With `store=False`, OpenAI would then
    compact again on every request. `LocalHistoryOpenAIClient` keeps the item, and the history provider
    marks what it replaced as excluded. A context provider couldn't do that: `after_run` hooks run in reverse
    order, so one listed after the history provider runs before the run's messages are saved.
24. **Check the prompt cache by diffing requests, not by reading the code.** Record two consecutive requests
    and find the first item that differs: everything after it misses the cache. That's how this app found
    that loading a skill made the next call miss on almost all of it, and that per-run context placed before
    the newest message cost the previous answer on every turn. By default the framework sends `instructions`
    as the top-level field and adds granted tools to `tools`, and both cost cache reuse on current models.
    See [Prompt caching](#prompt-caching).

## Security

This is a local, single-user app with **no login**. It only listens on `127.0.0.1` and rejects requests from
other websites. Don't expose it to a network.

- **Approval is what protects you.** File writes, shell commands and publishing need approval. Skills don't:
  loading one, reading its files and running its scripts never ask. Nor do reading workspace files, todos,
  memory, web search or background agents.
- **The MCP server decides what the agent is told.** Its instructions become the agent's instructions, and
  its skills' text goes into the conversation. Only connect the harness to a server you trust. Digests
  show that a file is what the server listed, not that the server is trustworthy. Skill scripts come from
  the server and run on your machine **without asking**, so connecting to a server means trusting its scripts.
- **The MCP server has no login** either, and only listens on `127.0.0.1`.
- **The shell isn't sandboxed.** Commands start in `workspace/`, but an approved command can reach anything
  your user account can. Read each one before approving it. For real isolation, use `DockerShellTool`.
- **Shell commands can't be approved for every future call**, only for identical arguments. Skill scripts
  never ask, including one the server changes before the harness next starts. `OPENAI_API_KEY` is removed
  from the environment both run in.
- **With `--shell`, the framework also checks the shell environment** (such as tool versions) without asking.
- **With `--shell`, the agent sometimes asks to run a command that does nothing**, such as `true`, alongside
  unrelated work. Decline it. Instructions telling it not to didn't stop this in testing.
- **Visuals are SVG the model wrote.** Before one is saved, scripts, embedded HTML, event handlers and links
  to anything outside the file are removed. The page shows it as an image, which can't run code or load
  anything, and the server sends it with a `Content-Security-Policy` that blocks scripts if you open it on
  its own.
- **Long-term memory saves things you mention without being asked.** Check the sidebar and delete anything
  you don't want kept. It's never meant to save secrets, but that relies on the model.
- **Data in `data/` isn't encrypted**, and includes full conversations. What the agent reads is sent to OpenAI,
  and web searches or background agents may include it too. Don't put secrets in `workspace/`.

## Settings

| Command option | Environment variable | Default |
|---|---|---|
| `--model` | `OPENAI_MODEL` | `gpt-6.2-sol` |
| `--context-window` | `HARNESS_CONTEXT_WINDOW` | `128000` |
| `--compaction` | `HARNESS_COMPACTION` (`local`, by the framework, or `openai`) | `local` |
| | `HARNESS_PROMPT_CACHE` (`full`, or `basic` for models before GPT-5.6) | `full` |
| | `HARNESS_MAX_OUTPUT_TOKENS` | `16000` |
| | `HARNESS_USER_ID` (selects the long-term memory) | `local-user` |
| | `HARNESS_MEMORY_TOKENS` (roughly how many tokens of facts each request gets) | `1500` |
| | `OPENAI_EMBEDDING_MODEL` (ranks facts for `recall_facts`) | `text-embedding-3-small` |
| | `HARNESS_REASONING_SUMMARY` (`auto`, `concise`, `detailed`, or `off` for models that don't reason) | `auto` |
| `--mcp-url` | `HARNESS_MCP_URL` | `http://127.0.0.1:8001/mcp` |
| `--shell` | | Off |
| `--port` | | `8000` |

`--context-window` is the point that compaction works towards, not the model's actual limit. Each model call
in testing started at about 10,000 input tokens, because the harness sends its instructions and tool definitions
every time. Much of that is usually cached, but longer tasks still add up. OpenAI counts those tokens towards
its compaction threshold too, so `--compaction openai` needs a budget of at least 20,000 tokens: try
`--compaction openai --context-window 40000`.

## Tests

```bash
python -m pytest
```

[`tests/test_mcp.py`](tests/test_mcp.py) doesn't call OpenAI and runs without a key. It covers the MCP server,
digest and frontmatter checks, scripts, the whole skill-grant flow with a scripted
model, OpenAI compaction against a fake Responses API, and a chart drawn, saved, served and deleted.
[`tests/test_visuals.py`](tests/test_visuals.py) renders every chart type in both themes and checks that
none has a layout problem, and tests the SVG sanitizer and checks. Both test files start the MCP server in-process, so you don't need it running.

The tests use the **real OpenAI API**, so they cost money. Nothing is mocked, and they take a minute or two. They check
what the harness did (its state, files and approvals), but a model can still occasionally take a different route
and fail a test. They're skipped if `OPENAI_API_KEY` isn't set.

## Project layout

```
harness_lab/
  agent.py             The harness setup. Start here.
  long_term_memory.py  Custom ContextProvider: saves facts from what you say and sends them to the agent
  current_date.py      Custom ContextProvider: tells every agent today's date
  tools.py             Publishing (needs approval), web search, and the runner for skill scripts
  runtime.py           Sessions, turns, approvals, stopping and recovery
  telemetry.py         Token use per model call, and tracing
  visuals.py           Saves the SVG images tools return and shows them in the conversation
  prompt_cache.py      Lays out each request for OpenAI's prompt cache
  openai_compaction.py OpenAI's server-side compaction (--compaction openai)
  remote.py            The connection to the MCP server: instructions, skills and tools
  remote_skills.py     Skills from the MCP server, and the tools each one grants
  server.py            HTTP API and live events
  static/              The web page (plain HTML, CSS and JavaScript; no build step)
lab_mcp_server/        The MCP server
  server.py            Instructions resource and tools
  skills_extension.py  The MCP skills extension: skills/list, skills/get, skill:// resources
  finance.py, tax.py   The calculations behind the tools
  visuals.py           The render_chart and show_svg tools: sanitizing and checking SVG
  charts.py            Draws charts as SVG from a data spec
  agent-instructions.md
  skills/              loan-analysis, tax-planning and data-visualization
workspace/             Files the agent can use
tests/test_live.py     End-to-end tests against OpenAI
tests/test_mcp.py      The MCP server and skill grants, without OpenAI
tests/test_visuals.py  Charts and the SVG checks, without OpenAI
requirements.txt       Pinned dependencies (requirements-dev.txt adds the test tools)
```
