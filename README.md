# Spice as an agent-to-agent (A2A) gateway & registry mediator

A self-contained demo showing **Spice as the model gateway, MCP tool/registry
provider, and observability plane between independent agents** — here, real
[NousResearch **Hermes**](https://github.com/NousResearch/hermes-agent) agents.
Agents are registered once, discover each other, and invoke each other for
specific tasks. Because every agent uses Spice for both its model *and* its
tools, the entire multi-agent conversation is captured and queryable in one
place.

The scenario is a hotel. A guest talks to one agent — the **Receptionist** —
through its **Hermes portal** (the production-like entry). The receptionist
discovers and delegates to specialist agents (**Housekeeping**, **Restaurant**)
depending on what the guest asks for.

```
  guest ── browser ──► Hermes PORTAL (:9119)  ── the Receptionist agent
                               │
   ┌───────────────────────────┼───────────────────────────────────────────┐
   │ RECEPTIONIST (real Hermes) │  drives its own agent loop                 │
   │   model  ───────────────►  │  Spice /v1/chat/completions  (gpt-4o)      │
   │   tools  ───────────────►  │  Spice /v1/mcp ─► agent_mesh broker        │
   │                            │     discover_agents() , invoke_agent()     │
   └────────────────────────────┼──────────────────────────────────────────┘
                                 │ invoke_agent("housekeeping", "...room 412...")
                                 ▼
              agent_mesh broker ──► HOUSEKEEPING (real Hermes) API server (:8642)
                                       model → Spice ;  tools → Spice /v1/mcp
                                       request_room_cleaning(...)  → work order

  SPICE  =  model gateway  +  MCP tool/registry provider (/v1/mcp re-exposes the broker)
            +  observability: every completion, tool call, and A2A hop in runtime.task_history
```

Spice wears **two hats at once**:

1. **Model + tool provider** — each Hermes agent points its model backend *and*
   its MCP tool source at Spice.
2. **Registry + broker** — the `agent_mesh` tool (re-exposed via Spice's
   `/v1/mcp`) lets one agent discover and invoke another. That `invoke_agent`
   call is the agent-to-agent hop, and it runs through Spice, so it — and
   everything it triggers — lands in `runtime.task_history`.

---

## The agents

| Agent | Spice model | Tools (scoped) | Entry | Role |
| --- | --- | --- | --- | --- |
| **Receptionist** | `receptionist` | `agent_mesh/discover_agents`, `agent_mesh/invoke_agent` | **Portal** (`:9119`) | Guest-facing router. Delegates anything it can't do itself. |
| **Housekeeping** | `housekeeping` | `agent_mesh/request_room_cleaning` | API server (`:8202`) | Cleaning, towels, turndown. |
| **Restaurant** | `restaurant` | `agent_mesh/place_room_service_order` | API server (`:8203`) | Room-service food & drink. |

Each agent is a **real Hermes gateway** (not a stub): its persona is a
`SOUL.md`, its model backend and MCP tools are Spice, and it drives its own
agent loop. The receptionist is reached through the **Hermes portal** (a human
chats in the browser); the delegates expose Hermes's **OpenAI-compatible API
server**, which is what `invoke_agent` calls.

## How it maps to the A2A asks

| Requirement | How this demo does it |
| --- | --- |
| **Register agents once** | Each agent = a Spice model + a `mcp-server/registry.json` entry + a Hermes config (`config.yaml` + `SOUL.md`). |
| **Discover the right agent** | `discover_agents()` returns the registry (name + capabilities); the receptionist's Hermes loop picks. |
| **Invoke for a specific task** | `invoke_agent(agent_id, message)` calls the target agent's Hermes API server and returns its reply. |
| **Central config of tools/capabilities** | One Spice spicepod + one broker registry declare the mesh; each agent's tool slice is declared in its Hermes config. |
| **Govern / monitor / audit centrally** | `runtime.task_history` records every completion, tool call, and A2A hop — see [`task-history-queries.md`](./task-history-queries.md). |
| **Restrict which agent sees which tool** | Two layers: per-agent `tools.include` in each Hermes config **and** — in the enterprise edition — Spice **Cedar policy** enforcing per-principal tool visibility at the gateway. See [Authorization](#authorization). |
| **Immutable signatures/instructions/tools** | Persona (`SOUL.md`), tool slice, and model are operator-owned declarative config, mounted read-only. |

## Prerequisites

- **Spice v2.0.1** (models-enabled) on your `PATH` — `spice version` shows `+models`.
- **Docker** + Docker Compose.
- The **Hermes image**: `docker pull nousresearch/hermes-agent:latest`.
- **`jq`** (for `demo.sh`), and an **OpenAI API key**.

## Quickstart

```bash
cp .env.example .env          # add OPENAI_API_KEY (+ SPICE_HTTP_PORT if 8090 is taken)

make up                       # build the broker + start the 3 Hermes agents
make spice                    # start spiced on the host (reads spicepod.yaml + .env)
```

Then drive it the **production-like way — through the portal**:

1. Open **http://localhost:9119** and sign in (`demo` / `demo`).
2. In the **Chat** tab, talk to the receptionist, e.g.
   *"Hi, this is room 412 — could someone clean my room and bring extra towels
   this afternoon?"*
3. Watch it delegate to Housekeeping and report back the work-order number.
4. `make trace` — see the whole cross-agent conversation in `task_history`.

Or drive it **scripted** (hits the receptionist's API server directly):

```bash
make demo                     # runs a few guest requests
./demo.sh "Room 808 — please make up the room and send a cheese plate and two iced teas."
```

## What you'll see

```
GUEST → receptionist:  clean room 412, extra towels, this afternoon

  receptionist  calls  agent_mesh/discover_agents          → sees housekeeping, restaurant
  receptionist  calls  agent_mesh/invoke_agent("housekeeping", "Clean room 412, extra towels…")
                          ↳ broker → housekeeping Hermes API server
                              housekeeping  calls  agent_mesh/request_room_cleaning("412", "extra towels")
                                                  → "Work order HK-2581 …"
RECEPTIONIST → guest:  All set — housekeeping will make up room 412 this afternoon
                       with extra towels. Your work order is HK-2581.
```

## Observability

This is the payoff. Every agent uses Spice for model *and* tools, so from the
Spice runtime alone you can answer "what did the agents do, who called whom, and
how long did each hop take?":

```sql
-- The cross-agent timeline (see task-history-queries.md for more)
SELECT start_time, task, labels['model'] AS agent, labels['tool'] AS tool,
       execution_duration_ms AS ms
FROM runtime.task_history
WHERE start_time >= NOW() - INTERVAL '10 minutes'
  AND (task = 'ai_chat' OR task LIKE 'tool_use::%')
ORDER BY start_time;
```

You'll see the **receptionist** chat, its `discover_agents` + `invoke_agent`
calls, then a **housekeeping** / **restaurant** chat with its own action tool —
all attributed per agent, from one `task_history`.
[`task-history-queries.md`](./task-history-queries.md) has queries for per-agent
request counts, every delegation hop, tool usage, latency splits, and failures.

## Authorization

This demo applies **no authorization** at the Spice layer — the broker is open
and every agent can reach the gateway. Tool scoping is done softly, per agent,
via `tools.include` in each Hermes config (the receptionist only includes
`discover_agents`/`invoke_agent`; housekeeping only `request_room_cleaning`).

In the **enterprise** edition this is exactly where governance lives. With the
**Cedar policy** flow you restrict, *at the Spice gateway*, which agent
(principal) may even **see or call** which tool — so the receptionist
physically cannot reach `request_room_cleaning`, housekeeping cannot reach
`invoke_agent`, and so on, regardless of what the agent's own config requests.
Every decision is still recorded in `task_history`. The mesh stays identical;
the per-agent boundaries are layered on top.

## How it works (the call chain)

1. Guest → **Hermes portal** (`:9119`) → the receptionist agent.
2. The receptionist (real Hermes) drives its loop, using Spice for the model and
   calling `agent_mesh/discover_agents` then `agent_mesh/invoke_agent` (tools it
   gets from Spice's `/v1/mcp`).
3. `invoke_agent` (in the `agent_mesh` broker) looks the agent up in
   `registry.json` and POSTs the task to the **housekeeping Hermes API server**.
4. Housekeeping (real Hermes) drives its own loop → `request_room_cleaning` →
   returns a confirmation.
5. The reply bubbles back: housekeeping → broker → receptionist → guest.

Because the agents use Spice for both model and tools, Spice is the single
observability/governance point for every hop.

> **Note on the audit trail.** The full tool-call + A2A-hop capture in
> `task_history` relies on Spice recording tool invocations made through the
> `/v1/mcp` gateway. The per-agent **completions** are captured by every Spice
> build; the **gateway tool-call** rows come from the MCP-gateway task-history
> auditing in current Spice.

## Extending it — add an agent

To add, say, a **Concierge**:

1. Add a `concierge` model to `spicepod.yaml` (plain passthrough).
2. Add a tool to `mcp-server/server.py` (e.g. `book_taxi`) and a `concierge`
   entry to `mcp-server/registry.json` (endpoint
   `http://hermes-concierge:8642/v1/chat/completions`).
3. Add `hermes/concierge/{config.yaml,SOUL.md}` (copy an existing agent; set the
   model name + `tools.include`).
4. Add a `hermes-concierge` service to `compose.yaml`.

`discover_agents()` surfaces it immediately and the receptionist can route to it.

## Why spiced runs on the host (and the all-in-compose alternative)

The runtime under test here is **v2.0.1**, and the only v2.0.1 models-enabled
build in this environment is the host `spice` binary — so spiced runs on the
host (`make spice`) and the agents + broker run in compose. Containers reach
spiced at `host.docker.internal:${SPICE_HTTP_PORT}`; spiced reaches the broker at
`127.0.0.1:9100`.

To run **everything** in compose, add a `spice` service (pinned models image),
point the agents' `SPICE_BASE_URL`/`SPICE_MCP_URL` at `http://spice:8090/...`,
and set the spicepod's broker tool URL to `http://mcp-server:9100/mcp`.

## Limitations (honest notes)

- **LLM-driven, not deterministic RPC.** The receptionist *decides* to delegate.
- **Synchronous + nested.** A two-agent turn runs two real Hermes loops back to
  back (~20–30s). For long agent work, an async task pattern (submit + poll)
  would fit better.
- **Separate traces across the hop.** The invoked agent's reasoning is a
  distinct `trace_id` (it arrives via a fresh request), correlated by time.
  Propagating `traceparent` through the broker would stitch them into one tree.

## Layout

```
spicepod.yaml              # 3 plain agent models + the agent_mesh broker + auth + task_history
compose.yaml               # mcp-server broker + 3 real Hermes agents
mcp-server/
  server.py                # discover_agents / invoke_agent (async) + action tools
  registry.json            # the agent registry (endpoints = Hermes API servers)
hermes/<agent>/
  config.yaml              # model → Spice, tools → Spice /v1/mcp (scoped), read-only
  SOUL.md                  # the agent's persona
demo.sh                    # scripted guest requests at the receptionist API
task-history-queries.md    # observability queries
scripts/latest-trace.sql   # `make trace`
```
