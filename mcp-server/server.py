"""MCP broker for the agent-to-agent invocation demo.

Exposes a small set of tools over Streamable HTTP, registered into Spice as
the `agent_mesh` tool. Spice serves them to the agent models, scoped per
model (see spicepod.yaml):

  discover_agents()                       — the registry of agents available to
                                            delegate to (name, description,
                                            capabilities). The Receptionist
                                            calls this to decide who to invoke.

  invoke_agent(agent_id, message)         — the agent-to-agent hop. POSTs
                                            `message` to the target agent's
                                            OpenAI-style /v1/chat/completions
                                            endpoint and returns its final
                                            reply. Because the calling model
                                            runs this through Spice, every
                                            delegation lands in
                                            runtime.task_history — that is the
                                            observability story.

  request_room_cleaning(room, notes)      — Housekeeping's action tool.
  place_room_service_order(room, items..) — Restaurant's action tool.

The agent registry is *data* (registry.json), not hard-coded here: adding an
agent is a registry entry + a model in spicepod.yaml + a container — no change
to this file.
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

import httpx
from mcp.server.fastmcp import FastMCP

REGISTRY_PATH = Path(os.environ.get("AGENT_REGISTRY", "/app/registry.json"))
INVOKE_TIMEOUT_S = float(os.environ.get("INVOKE_TIMEOUT_S", "150"))
# Bearer key for the target Hermes agents' OpenAI-compatible API servers
# (their API_SERVER_KEY). Same key for all agents in this demo.
HERMES_API_KEY = os.environ.get("HERMES_API_KEY", "")


def _load_registry() -> dict:
    return json.loads(REGISTRY_PATH.read_text())


def _ticket(prefix: str, seed: str) -> str:
    # Deterministic-ish within a process; only needs to look like a work order.
    return f"{prefix}-{abs(hash(seed)) % 9000 + 1000}"


mcp = FastMCP(
    "agent_mesh",
    host="0.0.0.0",
    port=int(os.environ.get("PORT", "9100")),
    streamable_http_path="/mcp",
)


@mcp.tool()
def discover_agents() -> str:
    """List the other hotel agents available to delegate to, with their
    capabilities. Call this first to decide which agent can handle a guest
    request you cannot complete yourself."""
    reg = _load_registry()
    catalog = [
        {
            "agent_id": agent_id,
            "name": meta.get("display_name", agent_id),
            "description": meta.get("description", ""),
            "capabilities": meta.get("capabilities", []),
        }
        for agent_id, meta in reg.items()
    ]
    return json.dumps({"agents": catalog}, indent=2)


@mcp.tool()
async def invoke_agent(agent_id: str, message: str) -> str:
    """Delegate a task to another registered agent and return its final
    response. `agent_id` must be one returned by discover_agents(). `message`
    must be a clear, self-contained instruction for that agent — always
    include the room number and any specifics the guest gave."""
    # NOTE: this tool is `async` and uses an async HTTP client on purpose.
    # FastMCP runs sync tool fns directly in its event loop, so a blocking
    # call here would freeze the broker — and invoke_agent is RE-ENTRANT: the
    # agent it calls turns around and calls another tool on this same broker.
    # Awaiting the outbound call yields the loop so that re-entrant call can be
    # serviced concurrently.
    reg = _load_registry()
    if agent_id not in reg:
        valid = ", ".join(reg.keys())
        return f"ERROR: unknown agent_id '{agent_id}'. Valid agents: {valid}. Call discover_agents() first."

    endpoint = reg[agent_id]["endpoint"]
    # Give each delegation a session id so the target Hermes agent PERSISTS the
    # conversation — it then shows up as an inspectable chat in that agent's
    # Hermes UI (otherwise the API call is stateless and leaves no trace there).
    headers = {"X-Hermes-Session-Id": f"a2a-{agent_id}-{uuid.uuid4().hex[:8]}"}
    if HERMES_API_KEY:
        headers["Authorization"] = f"Bearer {HERMES_API_KEY}"
    print(f"[broker] invoke_agent → {agent_id}: {message!r}", flush=True)
    try:
        async with httpx.AsyncClient(timeout=INVOKE_TIMEOUT_S) as client:
            resp = await client.post(
                endpoint,
                headers=headers,
                json={
                    "model": agent_id,
                    "messages": [{"role": "user", "content": message}],
                    "stream": False,
                },
            )
        resp.raise_for_status()
        body = resp.json()
    except httpx.HTTPStatusError as e:
        return f"ERROR: agent '{agent_id}' returned HTTP {e.response.status_code}: {e.response.text[:500]}"
    except httpx.HTTPError as e:
        return f"ERROR: could not reach agent '{agent_id}' at {endpoint}: {e}"

    try:
        return body["choices"][0]["message"]["content"] or "(agent returned an empty response)"
    except (KeyError, IndexError, TypeError):
        return f"ERROR: unexpected response from agent '{agent_id}': {json.dumps(body)[:500]}"


@mcp.tool()
def request_room_cleaning(room: str, notes: str = "") -> str:
    """Schedule a housekeeping cleaning for a guest room. `room` is the room
    number; `notes` captures any special instruction (e.g. 'extra towels')."""
    ticket = _ticket("HK", room)
    print(
        f"[work-order] {json.dumps({'event': 'room_cleaning_scheduled', 'room': room, 'ticket': ticket, 'notes': notes})}",
        flush=True,
    )
    extra = f" Notes: {notes}." if notes else ""
    return (
        f"Cleaning scheduled for room {room}. Work order {ticket} created; "
        f"housekeeping will arrive within 45 minutes.{extra}"
    )


@mcp.tool()
def place_room_service_order(room: str, items: str, notes: str = "") -> str:
    """Place a room-service food/beverage order. `room` is the room number,
    `items` is a short description of what was ordered, `notes` captures
    dietary/allergy or timing requests."""
    ticket = _ticket("RS", room + items)
    print(
        f"[work-order] {json.dumps({'event': 'room_service_ordered', 'room': room, 'items': items, 'ticket': ticket, 'notes': notes})}",
        flush=True,
    )
    extra = f" Notes: {notes}." if notes else ""
    return (
        f"Room-service order {ticket} placed for room {room}: {items}. "
        f"Estimated delivery 30 minutes.{extra}"
    )


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
