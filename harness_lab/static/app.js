// The server owns all state. This file draws it and sends the user's actions back.
// Text from the model, tools and files is always untrusted. It is added with textContent,
// except in markdown(), which escapes everything before adding any tags.

const $ = (id) => document.getElementById(id);

// Example prompts for the MCP server's two skills. Used by the tour and the welcome screen.
const PROMPTS = {
  debts: "I have the debts in debts.csv and can pay $600 a month in total. Should I pay off the highest rate or the smallest balance first? Run the skill's script.",
  retirement: "I earn $95,000 and file single. If I put $10,000 into my 401(k), how much of it actually comes out of my take-home pay? Compare traditional and Roth.",
  combined: "Our household's finances are in household.csv. Alex is due a $20,000 bonus. Should Alex put it into their traditional 401(k), or take it as cash and overpay our mortgage? It's $420,000 at 6.5% with 27 years left. Show what each option is worth.",
  household: "Work out our household's federal tax for 2026 from household.csv. Should we file jointly or separately, and what would cut our tax bill the most?",
  chart: "I'm presenting sales.csv to the leadership team. Make a slide-ready chart of how each region's revenue changed month by month, and a set of KPI tiles for April versus March.",
};

// Each item: [feature id, label, prompt]. The server ticks an item off once the harness really uses it.
const TOUR = [
  ["Skills", [
    ["skills", "Skills from the MCP server", PROMPTS.debts],
    ["skill_tools", "Tools a skill unlocks", PROMPTS.retirement],
    ["skills_combined", "Two skills, one answer", PROMPTS.combined],
    ["household_tax", "A skill's script on your data", PROMPTS.household],
    ["visuals", "Presentation-ready charts", PROMPTS.chart],
  ]],
  ["Harness", [
    ["todos", "Todos",
      "Review sales.csv: which region is declining, and what should we do about it? Break the work into todos and tick each one off as you go."],
    ["loop", "Automatic loop",
      "This is a test of the automatic loop. Add exactly two todos, 'Name one prime number' and 'Name one square number'. Complete only the first, then end your reply without doing the second. When the loop prompts you, finish the second."],
    ["session_memory", "Session memory",
      "Save a session memory file called decisions.md that says we are focusing on the South region. Then list your session memory files."],
    ["long_term_memory", "Long-term memory",
      "I work in retail sales and I prefer short bullet-point summaries. What day comes after Monday? (Then start a new session and ask what you prefer.)"],
    ["file_access", "Workspace files",
      "Read sales.csv, then write a three-line summary of it to summary.md in the workspace."],
    ["approvals", "Tool approvals",
      "Publish a one-paragraph report titled 'Harness test'. (Try declining it the first time.)"],
    ["background_agents", "Background agents",
      "At the same time, have Researcher list three common causes of falling regional sales and have Critic review this draft: 'South is down, so cut its budget.' Wait for both, then combine their results."],
    ["web_search", "Web search",
      "Search the web for the latest stable Python release. Reply in one sentence with the source."],
    ["shell", "Shell (needs --shell)",
      "Use the shell to count the lines in sales.csv."],
  ]],
];

let config = null;
let sessionId = null;
let state = null;
let source = null;
let streaming = null; // The assistant message being streamed: { node, text }
const toolCards = new Map();
const thoughts = new Map(); // Reasoning blocks in this turn, by reasoning item id
let thinking = null; // The reasoning block still streaming, if any
let work = null; // The open group of working steps: see addStep()
let loose = []; // The agent's latest text, still shown in full: [{ node, slot }]. See addStep().
let replaying = false; // True while redrawing saved history, so nothing is shown as still running

// --- Helpers ---------------------------------------------------------------

async function api(path, method = "GET", body) {
  const response = await fetch(`/api${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail;
    throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status})`);
  }
  return response.status === 204 ? null : response.json();
}

// Runs a user action and shows any error.
async function attempt(action) {
  try {
    showError(null);
    return await action();
  } catch (error) {
    showError(error.message);
  }
}

function showError(message) {
  $("error").hidden = !message;
  $("error").textContent = message ?? "";
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, onClick, className, label) {
  const node = el("button", className, text);
  node.type = "button";
  if (label) node.setAttribute("aria-label", label);
  node.addEventListener("click", onClick);
  return node;
}

function row(...children) {
  const node = el("li");
  node.append(...children);
  return node;
}

function fill(id, nodes, emptyText) {
  $(id).replaceChildren(...(nodes.length ? nodes : [el("li", "muted", emptyText)]));
}

function pretty(text) {
  try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text; }
}

function markdown(source) {
  // Sessions from earlier versions can contain OpenAI's raw citation markers. They have no URL, so
  // label them instead of guessing the source. The second pattern hides one still streaming in.
  source = source
    .replace(/\s?\ue200[^\s\ue201]{1,400}\ue201/g, " [source link missing]")
    .replace(/\ue200[^\s\ue201]{0,400}$/, "");

  const escape = (text) => text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const inline = (text) => text.split(/(`[^`]+`)/).map((part) => {
    if (/^`[^`]+`$/.test(part)) return `<code>${part.slice(1, -1)}</code>`;
    return part
      // Quotes are already escaped, so a URL can't break out of the href. Only http(s) is allowed.
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  }).join("");
  const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((cell) => inline(cell.trim()));

  const lines = escape(source).split("\n");
  const html = [];
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    if (line.startsWith("```")) {
      const code = [];
      for (i++; i < lines.length && !lines[i].startsWith("```"); i++) code.push(lines[i]);
      i++;
      html.push(`<pre><code>${code.join("\n")}</code></pre>`);
    } else if (/^#{1,6} /.test(line)) {
      html.push(`<h3>${inline(line.replace(/^#+ /, ""))}</h3>`);
      i++;
    } else if (line.trim().startsWith("|") && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1] ?? "")) {
      const head = cells(line).map((cell) => `<th>${cell}</th>`).join("");
      const body = [];
      for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) {
        body.push(`<tr>${cells(lines[i]).map((cell) => `<td>${cell}</td>`).join("")}</tr>`);
      }
      html.push(`<table><tr>${head}</tr>${body.join("")}</table>`);
    } else if (/^\s*([-*]|\d+\.) /.test(line)) {
      const tag = /^\s*\d/.test(line) ? "ol" : "ul";
      const marker = tag === "ol" ? /^\s*\d+\. / : /^\s*[-*] /;
      const items = [];
      for (; i < lines.length && marker.test(lines[i]); i++) items.push(`<li>${inline(lines[i].replace(marker, ""))}</li>`);
      html.push(`<${tag}>${items.join("")}</${tag}>`);
    } else if (line.trim()) {
      html.push(`<p>${inline(line)}</p>`);
      i++;
    } else {
      i++;
    }
  }
  return html.join("");
}

async function openViewer(title, load) {
  const body = await attempt(load);
  if (body === undefined) return;
  $("viewer-title").textContent = title;
  $("viewer-body").textContent = body;
  $("viewer").showModal();
}

// --- Conversation ----------------------------------------------------------

function add(node) {
  const box = $("transcript");
  box.querySelector(".welcome")?.remove();
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
  box.insertBefore(node, pinned?.spacer ?? null); // The spacer stays last.
  if (atBottom && !pinned) box.scrollTop = box.scrollHeight;
  return node;
}

// Follows new output only when no turn is pinned (see pinToTop()) and the view is already at the bottom.
function follow() {
  const box = $("transcript");
  if (!pinned && box.scrollHeight - box.scrollTop - box.clientHeight < 160) box.scrollTop = box.scrollHeight;
}

function addUser(text, injected) {
  const node = el("div", "user");
  if (injected) node.append(el("span", "tag", "Added to the running turn"));
  node.append(document.createTextNode(text));
  return add(node);
}

// A new turn scrolls its message to the top of the transcript, and the reply fills in below it without
// moving the view. A spacer after the reply makes room for that while the reply is still short, and
// shrinks as it grows. Messages added to a running turn don't move the view.
let pinned = null; // { node, spacer, scrolled }
// Space left above a pinned message. Less than the 12px gap between messages, so none of the one before shows.
const PIN_MARGIN = 8;

// `offset` restores a position the user scrolled to, relative to the message; otherwise it goes to the top.
function pinToTop(node, { offset = null, animate = true } = {}) {
  const box = $("transcript");
  pinned = { node, spacer: pinned?.spacer ?? el("div", "turn-spacer"), scrolled: offset !== null };
  box.append(pinned.spacer);
  fitSpacer();
  scrollTranscript(offset === null ? node.offsetTop - PIN_MARGIN : node.offsetTop + offset, animate);
}

// A quick ease-out scroll. The browser's own smooth scrolling takes too long and can't be sped up.
let scrolling = 0;
function scrollTranscript(top, animate) {
  const box = $("transcript");
  cancelAnimationFrame(scrolling);
  if (!animate || matchMedia("(prefers-reduced-motion: reduce)").matches) {
    box.scrollTop = top;
    return;
  }
  const start = box.scrollTop;
  const began = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - began) / 180);
    box.scrollTop = start + (top - start) * (1 - (1 - t) ** 3);
    if (t < 1) scrolling = requestAnimationFrame(step);
  };
  scrolling = requestAnimationFrame(step);
}

// Scrolling by hand means the user has chosen where to look: stop the animation and stay there.
for (const type of ["wheel", "touchmove", "keydown", "mousedown"]) {
  $("transcript").addEventListener(type, () => {
    cancelAnimationFrame(scrolling);
    if (pinned) pinned.scrolled = true;
  }, { passive: true });
}

function fitSpacer() {
  if (!pinned) return;
  const box = $("transcript");
  const { node, spacer } = pinned;
  const style = getComputedStyle(box);
  // Tall enough that the pinned message can sit at the top of the view.
  const needed = node.offsetTop - PIN_MARGIN + box.clientHeight - parseFloat(style.paddingBottom);
  spacer.style.height = `${Math.max(0, needed - spacer.offsetTop)}px`;
}

new ResizeObserver(fitSpacer).observe($("transcript"));
new MutationObserver(fitSpacer).observe($("transcript"), {
  childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["open"],
});

// The model labels a progress note between tool calls "commentary", so it's shown as interim from the
// first word. Without a label, text looks like an answer until a step follows it (see addStep()).
function addAssistant(text, phase) {
  foldLoose();
  const node = el("div", phase === "commentary" ? "assistant interim" : "assistant");
  node.innerHTML = markdown(text);
  loose.push({ node, slot: null });
  return add(node);
}

// Each turn's working steps (thinking, tool calls, and anything the agent says between them) go in one
// collapsed group, so the conversation shows what the user wrote and the agent's answers. The header
// shows the current step while the agent works, then a summary such as "Used 6 tools · thought for 9s".
//
// The agent's latest text stays in full below the group, so there's time to read it while more steps
// go into the group above it. Only new text from the agent replaces it: the earlier text then moves
// into the group, where a slot has kept its place among the steps. The text the agent ends its turn
// with is never replaced, so it stays out as the answer.
function addStep(node, item) {
  work ??= openWork();
  for (const text of loose) {
    if (!text.slot) {
      // A step followed it, so it was progress, not the answer: show it as interim where it is.
      text.node.classList.add("interim");
      text.slot = document.createComment("agent text");
      work.list.append(text.slot);
    }
  }
  work.list.append(node);
  work.items.push(item);
  work.refresh();
  return work;
}

function openWork() {
  const node = el("details", "work");
  const label = el("span", "label");
  const detail = el("span", "muted");
  const summary = el("summary");
  summary.append(label, detail);
  const list = el("div", "work-list");
  node.append(summary, list);
  // The group goes where its first step happened, which is above the text still shown in full.
  if (loose.length) loose[0].node.before(node);
  else add(node);

  const group = {
    list, items: [], live: !replaying, startedAt: Date.now(),
    refresh() {
      const tools = group.items.filter((item) => item.kind === "tool").length;
      const thoughts = group.items.filter((item) => item.kind === "thinking");
      const seconds = thoughts.reduce((sum, item) => sum + (item.block.seconds ?? 0), 0);
      const toolCount = `${tools} tool${tools === 1 ? "" : "s"}`;
      node.classList.toggle("live", group.live);
      if (group.live) {
        label.textContent = describeStep(group.items.at(-1));
        const elapsed = Math.floor((Date.now() - group.startedAt) / 1000);
        detail.textContent = ` · ${tools ? `${toolCount} · ` : ""}${elapsed}s`;
      } else {
        const parts = [];
        if (tools) parts.push(`used ${toolCount}`);
        if (thoughts.length) parts.push(`thought for ${seconds}s`);
        if (group.items.some((item) => item.compaction)) parts.push("compacted the conversation");
        const text = parts.join(" · ") || "worked";
        label.textContent = text[0].toUpperCase() + text.slice(1);
        detail.textContent = "";
      }
    },
  };
  return group;
}

// New text from the agent: the text before it was interim, so it moves into its place in the group.
function foldLoose() {
  loose = loose.filter((text) => {
    if (!text.slot) return true; // No step came after it, so there's nothing to fold it into.
    text.slot.replaceWith(text.node);
    return false;
  });
}

function describeStep(item) {
  if (item?.kind === "thinking") return headline(item.block.text) || "Thinking…";
  if (item?.kind === "tool") return item.done ? `Ran ${item.name}` : `Running ${item.name}…`;
  if (item?.kind === "note") return item.text;
  return "Working…";
}

// The user, the automatic loop or the end of the turn closes the group.
function closeWork() {
  settleThinking();
  if (work) {
    work.live = false;
    work.refresh();
  }
  work = null;
  loose = [];
}

function addTool(name, args, result) {
  const card = el("details", "tool");
  const summary = el("summary", "", `${name} `);
  const status = el("span", "state");
  const argsNode = el("pre");
  const resultNode = el("pre");
  summary.append(status);
  card.append(summary, argsNode, resultNode);
  const update = (newArgs, newResult) => {
    argsNode.textContent = pretty(newArgs);
    argsNode.hidden = !newArgs || newArgs === "{}";
    resultNode.textContent = pretty(newResult ?? "");
    resultNode.hidden = newResult === null;
    status.textContent = newResult === null ? "· no result yet" : "· done";
    item.done = newResult !== null;
    group?.refresh();
  };
  const item = { kind: "tool", name, done: false };
  const group = addStep(card, item);
  update(args, result);
  return update;
}

// A chart or other visual the agent made with render_chart or show_svg (see visuals.py). It goes in the
// conversation itself, not the work group, as an image: right-click to save it, or use its buttons.
const VISUAL_TOOLS = new Set(["render_chart", "show_svg"]);

function visualFile(name, result) {
  if (!VISUAL_TOOLS.has(name) || !result) return null;
  return /^Shown to the user as (\d{2,4}-[a-z0-9-]+\.svg)/.exec(result)?.[1] ?? null;
}

function addVisual(file, args) {
  let title = file.replace(/^\d+-/, "").replace(/\.svg$/, "").replaceAll("-", " ");
  try { title = JSON.parse(args).title || title; } catch { /* Arguments still streaming or not JSON. */ }
  const url = `/api/sessions/${sessionId}/visuals/${file}`;
  const base = file.replace(/^\d+-/, "").replace(/\.svg$/, "");
  const figure = el("figure", "visual");
  const img = el("img");
  img.src = url;
  img.alt = title;
  const svg = el("a", "", "SVG");
  svg.href = url;
  svg.download = `${base}.svg`;
  const open = el("a", "", "Open");
  open.href = url;
  open.target = "_blank";
  open.rel = "noopener";
  const actions = el("span", "actions");
  actions.append(button("PNG", () => attempt(() => downloadPng(img, `${base}.png`)), "", `Download ${title} as PNG`), svg, open);
  const caption = el("figcaption");
  caption.append(el("span", "title", title), actions);
  figure.append(img, caption);
  return add(figure);
}

// Draws the SVG onto a canvas at twice its size, so the PNG stays sharp on slides and high-density screens.
async function downloadPng(img, name) {
  await img.decode();
  const canvas = el("canvas");
  canvas.width = img.naturalWidth * 2;
  canvas.height = img.naturalHeight * 2;
  canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
  const link = el("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
}

// The model's reasoning, one block per reasoning step, between the tool calls it led to. While it
// streams, the collapsed header shows the latest heading and a timer, replaced as it goes; expand it
// to watch the whole summary. Once the step ends it reads "Thought for 12s" and keeps the full text.
function addThinking(text, seconds, live) {
  const card = el("details", "thinking");
  const label = el("span", "label");
  const detail = el("span", "muted");
  const body = el("div", "thinking-body");
  const summary = el("summary");
  summary.append(label, detail);
  card.append(summary, body);
  // A step with no summary has nothing to expand.
  summary.addEventListener("click", (event) => { if (!block.text) event.preventDefault(); });
  const block = {
    text, seconds, live,
    startedAt: Date.now() - seconds * 1000,
    draw() {
      card.classList.toggle("live", block.live);
      card.classList.toggle("empty", !block.text);
      const title = headline(block.text);
      if (block.live) {
        const elapsed = Math.max(block.seconds, Math.floor((Date.now() - block.startedAt) / 1000));
        label.textContent = title || "Thinking…";
        detail.textContent = ` · ${elapsed}s`;
      } else {
        label.textContent = block.seconds === null ? "Thought" : `Thought for ${block.seconds}s`;
        detail.textContent = title ? ` · ${title}` : "";
      }
      body.innerHTML = markdown(block.text);
    },
  };
  block.draw();
  block.group = addStep(card, { kind: "thinking", block });
  return block;
}

// The latest bold heading of a reasoning summary, or else the end of its last line.
function headline(text) {
  const headings = [...text.matchAll(/^\*\*(.+?)\*\*\s*$/gm)];
  if (headings.length) return headings.at(-1)[1];
  const last = text.trim().split("\n").at(-1)?.replace(/\*\*/g, "") ?? "";
  return last.length > 90 ? `…${last.slice(-90)}` : last;
}

// Anything else the agent does ends the reasoning step that came before it.
function settleThinking() {
  if (!thinking) return;
  thinking.live = false;
  thinking.draw();
  thinking = null;
}

setInterval(() => {
  thinking?.draw();
  if (work?.live) work.refresh();
}, 1000);

// OpenAI's server-side compaction (--compaction openai) is a step in the work group: "compacting" while
// OpenAI summarizes, then done. The summary is encrypted, so there's nothing more to show.
let compacting = null;
function addCompaction(done) {
  const item = { kind: "note", text: "", compaction: true };
  const node = el("div", "note");
  const finish = () => {
    item.text = "OpenAI compacted the conversation";
    node.textContent = item.text;
    work?.refresh();
  };
  item.text = node.textContent = "Compacting the conversation…";
  addStep(node, item);
  if (done) finish();
  return finish;
}

function addLoopNote(text) {
  closeWork();
  add(el("div", "note", `Automatic loop: ${text}`));
}

function renderTranscript(items) {
  streaming = null;
  thinking = null;
  work = null;
  loose = [];
  compacting = null;
  thoughts.clear();
  toolCards.clear();
  pinned = null;
  $("transcript").replaceChildren();
  replaying = true;
  for (const item of items) {
    if (item.kind === "user") { closeWork(); addUser(item.text); }
    else if (item.kind === "assistant") addAssistant(item.text, item.phase);
    else if (item.kind === "tool") {
      const update = addTool(item.name, item.args, item.result);
      if (item.id) toolCards.set(item.id, { name: item.name, args: item.args, update });
      const file = visualFile(item.name, item.result);
      if (file) addVisual(file, item.args);
    }
    else if (item.kind === "thinking") addThinking(item.text, item.seconds, false);
    else if (item.kind === "loop") addLoopNote(item.text);
    else if (item.kind === "compaction") addCompaction(true);
    else if (item.kind === "search") addStep(el("div", "note", "Searched the web"), { kind: "note", text: "Searched the web" });
  }
  replaying = false;
  // The last group stays open. A turn that resumes after an approval has no user message to close it,
  // so its steps carry on in the same group, as they will when the history is redrawn at the end.
  // A new message from the user closes it, and the next turn starts a group of its own.
  if (!items.length) {
    $("transcript").append(welcome());
    $("transcript").scrollTop = 0;
  } else {
    $("transcript").scrollTop = $("transcript").scrollHeight;
  }
}

// --- Welcome screen, shown until a session's first message -----------------

const FEATURES = [
  ["Session memory", "Notes the agent keeps for this session only, such as decisions and drafts. They're deleted with the session."],
  ["Long-term memory", "Lasting facts about you, picked up from what you say and sent with every request, in every session. Ask it to remember or forget something, or remove a fact with ✕."],
  ["Todos and the automatic loop", "Multi-step work becomes a todo list that the agent ticks off. If it stops with todos still open, the loop prompts it to carry on."],
  ["Approvals you control", "Writing files, publishing and shell commands ask first. Approve once, for the same arguments, or for the rest of the session, and revoke at any time. Skills load and run without asking."],
  ["Background agents", "Researcher and Critic take on independent pieces of work in parallel while the agent carries on."],
  ["Files and the web", "The agent reads and writes the shared workspace, and searches the web with linked sources."],
  ["Context compaction", "As the context window fills, older tool results are compacted, by the framework or by OpenAI. The Context meter shows what's in use."],
  ["Steer it, stop it, resume it", "Send a message while it works to change course. Sessions, todos and pending approvals survive a restart."],
  ["Traces", "Every model call, tool call and agent run is an OpenTelemetry span in the Trace panel."],
];

function welcome() {
  const node = el("div", "welcome");
  node.append(
    el("p", "eyebrow", "Harness Lab · Microsoft Agent Framework"),
    el("h2", "", "An agent harness whose know-how arrives over MCP"),
    el("p", "lede", "Chat with an agent while the panels on the right show what the harness is doing. Its instructions, its skills and the tools those skills use all come from a remote MCP server, and each piece is loaded only when the agent needs it."),
  );

  const mcp = el("section", "mcp");
  const head = el("div", "mcp-head");
  head.append(el("span", "pulse"), el("span", "", "Connected to "), el("code", "", config?.mcp_url ?? "the MCP server"));
  const steps = el("ol", "steps");
  for (const [title, text] of [
    ["Instructions", `The system prompt is the server's ${config?.instructions_uri ?? ""} resource, read once at startup.`],
    ["Skills", "Only each skill's name and description start in context. SKILL.md, references and scripts are fetched when the agent loads or reads them, and each is checked against its SHA-256 digest."],
    ["Tools", "A skill's allowed-tools stay hidden until the skill loads, then join the turn that's running. Watch it happen in the Skills from MCP panel."],
  ]) {
    const step = el("li");
    step.append(el("strong", "", title), el("span", "", text));
    steps.append(step);
  }
  const skills = el("div", "skill-grid");
  for (const skill of config?.skills ?? []) {
    const card = el("div", "skill-card");
    const tools = el("div", "chips");
    for (const tool of skill.tools) tools.append(el("span", "chip hidden", tool));
    card.append(
      el("strong", "mono", skill.name),
      el("p", "muted", skill.description),
      tools,
      el("p", "muted", `${skill.files.length} files: ${skill.files.join(", ")}`),
    );
    skills.append(card);
  }
  mcp.append(head, steps, skills);
  node.append(mcp);

  node.append(el("h3", "", "Also in the harness"));
  const features = el("div", "feature-grid");
  for (const [title, text] of FEATURES) {
    const card = el("div", "feature");
    card.append(el("strong", "", title), el("p", "muted", text));
    features.append(card);
  }
  node.append(features);

  node.append(el("h3", "", "Try one"));
  const tries = el("div", "tries");
  for (const [label, prompt] of [
    ["401(k) or mortgage? Uses both skills", PROMPTS.combined],
    ["Our household's tax, from household.csv", PROMPTS.household],
    ["Pay off debts.csv the smart way", PROMPTS.debts],
    ["Slide-ready charts of sales.csv", PROMPTS.chart],
  ]) {
    const choice = button("", () => { $("input").value = prompt; $("input").focus(); }, "try");
    choice.append(el("strong", "", label), el("span", "muted", prompt));
    tries.append(choice);
  }
  node.append(tries, el("p", "muted hint", "Or work down the feature tour on the left. Each feature is ticked off when the harness really uses it."));
  return node;
}

// --- Harness state ---------------------------------------------------------

function renderState(next) {
  state = next;
  const open = state.todos.filter((todo) => !todo.is_complete).length;
  $("todo-count").textContent = state.todos.length ? `${state.todos.length - open} of ${state.todos.length} done` : "";
  fill("todos", state.todos.map((todo) => {
    const item = row(el("span", "tick", todo.is_complete ? "✓" : "○"), el("span", "grow", todo.title));
    if (todo.is_complete) item.className = "todo-done";
    if (todo.description) item.title = todo.description;
    return item;
  }), "No todos yet");

  fill("memory-files", state.memory_files.map((name) => fileRow("memory", name)), "No files yet");
  fill("workspace-files", state.workspace_files.map((name) => fileRow("workspace", name)), "Empty");
  const used = new Set(state.facts_used);
  $("facts-count").textContent = state.facts.length ? `${used.size} of ${state.facts.length} sent last time` : "";
  fill("facts", state.facts.map((fact) => {
    const item = row(
      el("span", "tick", used.has(fact.id) ? "●" : "○"),
      el("span", "grow", fact.fact),
      el("span", "muted", fact.source === "auto" ? "auto" : "asked"),
      button("✕", () => attempt(async () => {
        await api(`/facts/${fact.id}`, "DELETE");
        renderState((await api(`/sessions/${sessionId}`)).state);
      }), "icon", `Forget: ${fact.fact}`),
    );
    if (used.has(fact.id)) item.className = "fact-used";
    item.title = `${used.has(fact.id) ? "Sent" : "Not sent"} with the last request. ` +
      (fact.source === "auto" ? "Saved automatically from something you said." : "Saved because you asked.");
    return item;
  }), "Nothing saved yet");
  fill("background", state.background.map((task) => row(
    el("span", "grow", `${task.agent_name}: ${task.description}`),
    el("span", `status-${task.status}`, task.status),
  )), "No tasks");
  renderSkills(state.skills);
  fill("rules", state.rules.map((rule, index) => row(
    el("span", "grow", describeRule(rule)),
    button("✕", () => attempt(() => api(`/sessions/${sessionId}/rules/${index}`, "DELETE")), "icon",
      `Revoke approval for ${rule.tool_name}`),
  )), "None");

  $("spans").replaceChildren();
  if (state.spans.length) state.spans.forEach(addSpan);
  else fill("spans", [], "Nothing recorded since the server started");
  renderUsage(state.usage);
  renderApprovals();
  renderTour(state.features);
  showError(state.error);
  setRunning(state.running);
}

function fileRow(area, name) {
  return row(button(name, () => openViewer(name, async () =>
    (await api(`/sessions/${sessionId}/file?${new URLSearchParams({ area, name })}`)).content), "link"));
}

// The meter measures a request's input against the budget: the context window, less what's kept for the
// reply. Its ticks mark where compaction acts.
function renderUsage(usage) {
  const n = (value) => (value ?? 0).toLocaleString();
  const used = usage.context ?? 0;
  const budget = state.input_budget;
  const thresholds = state.compaction_thresholds ?? [];
  // Green: read from the cache. Red: the rest, processed at the full input price.
  const cached = Math.min(usage.context_cached ?? 0, used);
  const filled = Math.min(100, (used / budget) * 100);
  const cachedWidth = Math.min(filled, (cached / budget) * 100);
  $("meter-cached").style.width = `${cachedWidth}%`;
  $("meter-uncached").style.width = `${filled - cachedWidth}%`;
  $("meter").title = used ? `Last model call: ${n(cached)} tokens from the cache, ${n(used - cached)} not` : "";
  $("meter").querySelectorAll(".tick").forEach((tick) => tick.remove());
  for (const { tokens, action } of thresholds.filter(({ tokens }) => tokens < budget)) {
    const tick = el("div", "tick");
    tick.style.left = `${(tokens / budget) * 100}%`;
    tick.title = `${n(tokens)}: ${action}`;
    $("meter").append(tick);
  }
  $("context-used").textContent =
    `${n(used)} of ${n(budget)} input tokens in the last model call` +
    (used ? ` (${Math.round((cached / used) * 100)}% cached)` : "");
  const where = thresholds.map(({ tokens, action }) => `at ${n(tokens)}, ${action}`).join("; ");
  $("context").textContent = [
    where && `${where[0].toUpperCase()}${where.slice(1)}.`,
    `The budget is the ${n(state.context_window)}-token window, less ${n(state.reply_tokens)} kept for the reply.`,
  ].filter(Boolean).join("\n");
}

// Progressive disclosure, one skill at a time. Every skill's name and description is always in the
// instructions. SKILL.md arrives when the agent loads the skill, along with the tools it grants, and each
// reference file or script output only when the agent reads or runs it.
const MARKS = { in_context: "●", compacted: "◐", waiting: "◔", available: "○", hidden: "○" };
const FILE_STATES = {
  instructions: { in_context: "loaded", compacted: "compacted", waiting: "awaiting approval", available: "not loaded" },
  resource: { in_context: "read", compacted: "compacted", waiting: "awaiting approval", available: "not read" },
  script: { in_context: "output in context", compacted: "compacted", waiting: "awaiting approval", available: "not run" },
};
let shownSkillStates = null; // What the panel last showed, so a change can be highlighted.

function renderSkills(skills) {
  const loaded = skills.filter((skill) => skill.files[0].state === "in_context").length;
  $("skills-count").textContent = skills.length ? `${skills.length} advertised, ${loaded} loaded` : "";
  const previous = shownSkillStates;
  shownSkillStates = new Map();
  const item = (key, state, ...children) => {
    const node = row(el("span", `mark ${state}`, MARKS[state]), ...children);
    shownSkillStates.set(key, state);
    // Highlight what just came into context, but not everything on the first draw of a session.
    if (previous && previous.get(key) !== state && state === "in_context") node.classList.add("fresh");
    return node;
  };

  $("skills").replaceChildren(...(skills.length ? skills.map((skill) => {
    const card = el("div", "skill");
    const stage = skill.files[0].state === "in_context" ? "loaded" : skill.files[0].state === "waiting" ? "awaiting approval" : "advertised";
    const head = el("div", "skill-head");
    head.append(el("strong", "", skill.name), el("span", `stage ${stage.replace(" ", "-")}`, stage));
    card.append(head);

    const list = el("ul");
    const advert = item(`${skill.name}:advert`, "in_context", el("span", "grow", "Name and description"),
      el("span", "muted", `~${skill.advertised_tokens} tok`));
    advert.title = skill.description;
    list.append(advert);
    for (const file of skill.files) {
      // A script's source never enters the context; only its output does, once it has run.
      const size = file.kind === "script" ? "runs locally" : `~${file.tokens} tok`;
      const node = item(`${skill.name}:${file.name}`, file.state, el("span", "grow mono file", file.name),
        el("span", "muted", size));
      node.title = `${file.name}: ${FILE_STATES[file.kind][file.state]}`;
      list.append(node);
    }
    card.append(list);

    const tools = el("div", "skill-tools");
    tools.append(el("span", "muted", "Tools:"));
    for (const tool of skill.tools) {
      const key = `${skill.name}:tool:${tool.name}`;
      const chip = el("span", `chip ${tool.state}`, `${MARKS[tool.state]} ${tool.name}${tool.uses ? ` ×${tool.uses}` : ""}`);
      chip.title = tool.state === "in_context" ? "Offered to the model on every call" : "Hidden until the skill is loaded";
      if (previous && previous.get(key) !== tool.state && tool.state === "in_context") chip.classList.add("fresh");
      shownSkillStates.set(key, tool.state);
      tools.append(chip);
    }
    card.append(tools);
    return card;
  }) : [el("p", "muted", "The MCP server offers no skills.")]));
}

function addSpan(span) {
  $("spans").querySelector(".muted")?.remove();
  const tokens = span.input_tokens ? ` · ${span.input_tokens}→${span.output_tokens ?? 0} tok` : "";
  const item = row(el("span", `grow${span.error ? " span-error" : ""}`, span.name), el("span", "", `${span.ms} ms${tokens}`));
  $("spans").prepend(item);
}

function describeRule(rule) {
  if (!rule.arguments) return `${rule.tool_name} (any arguments)`;
  // Each argument is stored as JSON text.
  const values = Object.values(rule.arguments).map((value) => {
    try { return JSON.stringify(JSON.parse(value)).replace(/^"|"$/g, ""); } catch { return value; }
  });
  return `${rule.tool_name} (only ${values.join(", ")})`;
}

function renderApprovals() {
  $("approvals").replaceChildren(...state.pending.map((request) => {
    const box = el("div", "approval");
    const actions = el("div", "actions");
    const answer = (decision) => attempt(async () => {
      for (const node of actions.children) node.disabled = true;
      try {
        await api(`/sessions/${sessionId}/approvals`, "POST", { id: request.id, decision });
      } catch (error) {
        for (const node of actions.children) node.disabled = false;
        throw error;
      }
    });
    actions.append(button("Approve once", () => answer("once"), "primary"));
    actions.append(button("Always, with these arguments", () => answer("always_args")));
    if (request.allow_always_tool) actions.append(button("Always allow this tool", () => answer("always_tool")));
    actions.append(button("Decline", () => answer("deny")));
    box.append(el("strong", "", `Allow ${request.tool}?`), el("pre", "", pretty(request.args)));
    box.append(actions);
    return box;
  }));
}

function setRunning(running) {
  state.running = running;
  const blocked = !running && state.pending.length > 0;
  $("stop").hidden = !running;
  $("send").textContent = running ? "Add to this turn" : "Send";
  $("send").disabled = blocked;
  $("input").placeholder = running ? "Send a message to the agent while it works" : "Message the agent";
  $("hint").textContent = blocked ? "Answer the approval above to continue."
    : running ? "Working…" : "Enter to send, Shift+Enter for a new line";
}

function renderTour(features) {
  const seen = new Set(features);
  const done = (items) => items.filter(([id]) => seen.has(id)).length;
  const all = TOUR.flatMap(([, items]) => items);
  $("tour-count").textContent = `${done(all)} of ${all.length}`;
  $("tour").replaceChildren(...TOUR.flatMap(([title, items]) => {
    const heading = el("h3", "", `${title} `);
    heading.append(el("span", "muted", `${done(items)} of ${items.length}`));
    const list = el("ol");
    list.append(...items.map(([id, label, prompt]) => {
      const node = button("", () => {
        $("input").value = prompt;
        $("input").focus();
      });
      node.append(el("span", "tick", seen.has(id) ? "✓" : "○"), el("span", "", label));
      node.title = prompt;
      const item = el("li", seen.has(id) ? "seen" : "");
      item.append(node);
      return item;
    }));
    return [heading, list];
  }));
}

// --- Live events -----------------------------------------------------------

const handlers = {
  view: (event) => { renderTranscript(event.transcript); renderState(event.state); },
  state: (event) => renderState(event.state),
  running: (event) => {
    if (event.running && work && !work.live) { // Resuming after an approval: the group is live again.
      work.live = true;
      work.startedAt = Date.now();
      work.refresh();
    }
    showError(null);
    state.pending = [];
    renderApprovals();
    setRunning(event.running);
    refreshSessions();
  },
  user: (event) => {
    closeWork();
    streaming = null;
    const node = addUser(event.text, event.injected);
    if (!event.injected) pinToTop(node);
  },
  reasoning: (event) => {
    streaming = null;
    let block = thoughts.get(event.id);
    if (!block) {
      settleThinking();
      block = addThinking("", event.seconds, true);
      thoughts.set(event.id, block);
    }
    thinking = block.live ? block : thinking;
    block.text += event.text;
    block.seconds = event.seconds;
    block.draw();
    block.group.refresh();
    follow();
  },
  text: (event) => {
    settleThinking();
    streaming ??= { node: addAssistant("", event.phase), text: "" };
    streaming.text = event.replace ? event.text : streaming.text + event.text;
    streaming.node.innerHTML = markdown(streaming.text);
    follow();
  },
  // Arguments arrive in pieces, sometimes followed by the full value (event.replace).
  tool_call: (event) => {
    settleThinking();
    streaming = null;
    let card = toolCards.get(event.id);
    if (!card) {
      card = { name: event.name, args: "", update: addTool(event.name, "", null) };
      toolCards.set(event.id, card);
    }
    card.args = event.replace ? event.args : card.args + event.args;
    card.update(card.args, null);
  },
  tool_result: (event) => {
    const card = toolCards.get(event.id);
    card?.update(card.args, event.result);
    const file = visualFile(card?.name, event.result);
    if (file) {
      addVisual(file, card.args);
      follow();
    }
  },
  loop: (event) => { streaming = null; addLoopNote(event.text); },
  compaction: (event) => {
    settleThinking();
    streaming = null;
    // OpenAI can announce the same compaction more than once before it finishes.
    if (event.status === "compacting") {
      compacting ??= addCompaction(false);
      return;
    }
    (compacting ?? addCompaction(false))();
    compacting = null;
  },
  usage: (event) => { state.usage = event.usage; renderUsage(event.usage); },
  span: (event) => { state.spans.push(event.span); addSpan(event.span); },
  features: (event) => { state.features = event.features; renderTour(event.features); },
  // The saved history is the source of truth, so redraw from it when a turn ends.
  done: async () => {
    closeWork();
    const id = sessionId;
    const view = await attempt(() => api(`/sessions/${id}`));
    if (view && id === sessionId && !view.state.running) {
      // Keep open whichever groups the user opened while the turn ran.
      const opened = [...document.querySelectorAll("#transcript details.work")].map((node) => node.open);
      // Keep the turn's message where it is: redrawing would otherwise scroll to the bottom.
      const box = $("transcript");
      const users = [...box.querySelectorAll(":scope > .user")];
      const turn = pinned && {
        index: users.indexOf(pinned.node),
        offset: pinned.scrolled ? box.scrollTop - pinned.node.offsetTop : null,
      };
      renderTranscript(view.transcript);
      document.querySelectorAll("#transcript details.work").forEach((node, i) => { node.open = opened[i] ?? false; });
      const again = turn && box.querySelectorAll(":scope > .user")[turn.index];
      if (again) pinToTop(again, { offset: turn.offset, animate: false });
      renderState(view.state);
    }
    refreshSessions();
  },
};

function openSession(id) {
  source?.close();
  sessionId = id;
  shownSkillStates = null; // A different session: don't highlight its skills as if they just arrived.
  localStorage.setItem("session", id);
  source = new EventSource(`/api/sessions/${id}/events`);
  source.onmessage = (message) => {
    const event = JSON.parse(message.data);
    handlers[event.kind]?.(event);
  };
  source.onerror = () => showError("Lost the connection to the server. Reconnecting…");
  return refreshSessions();
}

async function refreshSessions() {
  const sessions = await api("/sessions").catch(() => null);
  if (!sessions) return;
  $("title").textContent = sessions.find((session) => session.id === sessionId)?.title ?? "";
  $("sessions").replaceChildren(...sessions.map((session) => {
    const item = el("div", `session${session.id === sessionId ? " active" : ""}`);
    const name = button(`${session.running ? "● " : ""}${session.title}`, () => openSession(session.id), "name");
    name.title = session.title;
    item.append(
      name,
      button("✎", () => attempt(async () => {
        const title = prompt("Session name", session.title)?.trim();
        if (!title) return;
        await api(`/sessions/${session.id}`, "PATCH", { title });
        await refreshSessions();
      }), "icon", `Rename ${session.title}`),
      button("✕", () => attempt(async () => {
        if (!confirm(`Delete "${session.title}" and its session memory?`)) return;
        if (session.id === sessionId) source?.close();
        await api(`/sessions/${session.id}`, "DELETE");
        if (session.id === sessionId) await openInitialSession();
        else await refreshSessions();
      }), "icon", `Delete ${session.title}`),
    );
    return item;
  }));
}

async function openInitialSession() {
  const sessions = await api("/sessions");
  const saved = sessions.find((session) => session.id === localStorage.getItem("session"));
  const id = saved?.id ?? sessions[0]?.id ?? (await api("/sessions", "POST")).id;
  await openSession(id);
}

// --- User actions ----------------------------------------------------------

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = $("input").value.trim();
  if (!text || $("send").disabled) return;
  attempt(async () => {
    await api(`/sessions/${sessionId}/messages`, "POST", { text });
    $("input").value = "";
  });
});
$("input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
});
// Light, dark, or the system setting (auto). index.html applies the saved choice before the page draws.
function setTheme(theme) {
  if (theme === "auto") {
    delete document.documentElement.dataset.theme;
    localStorage.removeItem("theme");
  } else {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }
  for (const node of $("theme").children) node.setAttribute("aria-pressed", String(node.dataset.theme === theme));
}
for (const node of $("theme").children) node.addEventListener("click", () => setTheme(node.dataset.theme));
setTheme(document.documentElement.dataset.theme ?? "auto");

$("stop").addEventListener("click", () => attempt(() => api(`/sessions/${sessionId}/stop`, "POST")));
$("new-session").addEventListener("click", () => attempt(async () => openSession((await api("/sessions", "POST")).id)));
$("raw").addEventListener("click", () => openViewer("Saved session state", async () =>
  JSON.stringify(await api(`/sessions/${sessionId}/raw`), null, 2)));

attempt(async () => {
  config = await api("/config");
  $("config").textContent = `${config.model} · shell ${config.shell ? "on" : "off"} · user ${config.user_id}`;
  await openInitialSession();
});
