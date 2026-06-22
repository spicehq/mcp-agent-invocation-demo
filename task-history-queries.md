# Task history queries — the observability layer

Every model completion and tool call in this demo — **including the cross-agent
`invoke_agent` hop** — is recorded in `runtime.task_history`, because each real
Hermes agent uses Spice for both its model *and* its tools. This is the whole
point of putting Spice in the middle: one server shows you the entire
multi-agent conversation, attributed per agent.

Run these through any Spice SQL interface (with the demo API key, since auth is
on). E.g. over HTTP:

```bash
curl -s http://127.0.0.1:8095/v1/sql -H 'X-API-Key: demo-key' \
  -H 'Content-Type: text/plain' --data-binary 'SELECT ...'
```

> `runtime.task_history` is in-memory and retains entries for 8h by default.
> Drive a request or two (open the portal at :9119, or `./demo.sh`) first.

## Task / label cheat sheet

| Column                  | Notes                                                            |
| ----------------------- | ---------------------------------------------------------------- |
| `trace_id`              | One per top-level request (`ai_chat`).                           |
| `span_id` / `parent_span_id` | Build the tree within a trace.                              |
| `task`                  | `ai_chat`, `ai_completion`, `tool_use::<name>`.                  |
| `labels['model']`       | On `ai_chat` / `ai_completion`: `receptionist`/`housekeeping`/`restaurant`. |
| `labels['tool']`        | On `tool_use::*`: the tool name.                                 |
| `execution_duration_ms` | Wall-clock for this span.                                        |
| `input` / `captured_output` | Prompt / args / response (truncated).                       |

> MCP tool task names are namespaced by catalog: `tool_use::<catalog>/<tool>`
> (e.g. `tool_use::agent_mesh/invoke_agent`,
> `tool_use::hotel_ops/request_room_cleaning`). The queries below use `LIKE`
> patterns (e.g. `%invoke_agent`) so they match regardless — confirm the exact
> strings with query #1.

---

## 1. The cross-agent timeline (start here)

The single most illustrative view: one guest request fanning out across three
agents, in time order. You should see the **receptionist** chat, its
`discover_agents` + `invoke_agent` calls, then a **housekeeping** and/or
**restaurant** chat with their own action tools — all from one `task_history`.

```sql
SELECT
    start_time,
    task,
    labels['model']                                  AS model,
    labels['tool']                                   AS tool,
    execution_duration_ms                            AS ms,
    SUBSTRING(COALESCE(input, ''), 1, 60)            AS input_preview,
    SUBSTRING(COALESCE(captured_output, ''), 1, 60)  AS output_preview
FROM runtime.task_history
WHERE start_time >= NOW() - INTERVAL '10 minutes'
  AND (task = 'ai_chat' OR task LIKE 'tool_use::%')
ORDER BY start_time;
```

## 2. Who handled what — requests per agent

```sql
SELECT
    labels['model']                    AS agent,
    COUNT(*)                           AS chats,
    ROUND(AVG(execution_duration_ms))  AS avg_ms,
    SUM(CASE WHEN error_message IS NOT NULL THEN 1 ELSE 0 END) AS errors
FROM runtime.task_history
WHERE task = 'ai_chat'
  AND start_time >= NOW() - INTERVAL '1 HOUR'
GROUP BY labels['model']
ORDER BY chats DESC;
```

## 3. Delegations — every agent-to-agent hop

Each row is one `invoke_agent` call: the receptionist handing a task to another
agent. `input` shows which agent + what instruction; `captured_output` shows
what came back.

```sql
SELECT
    start_time,
    execution_duration_ms                             AS ms,
    SUBSTRING(COALESCE(input, ''), 1, 120)            AS delegated_call,
    SUBSTRING(COALESCE(captured_output, ''), 1, 120)  AS agent_response,
    error_message
FROM runtime.task_history
WHERE task LIKE '%invoke_agent'
  AND start_time >= NOW() - INTERVAL '1 HOUR'
ORDER BY start_time DESC;
```

## 4. Tool usage by agent

Which tools fired, how often, how slow. Pair the tool with the model that
called it via `trace_id`.

```sql
SELECT
    labels['tool']                     AS tool,
    COUNT(*)                           AS calls,
    ROUND(AVG(execution_duration_ms))  AS avg_ms,
    SUM(CASE WHEN error_message IS NOT NULL THEN 1 ELSE 0 END) AS errors
FROM runtime.task_history
WHERE task LIKE 'tool_use::%'
  AND start_time >= NOW() - INTERVAL '1 HOUR'
GROUP BY labels['tool']
ORDER BY calls DESC;
```

## 5. Full tree of the most recent receptionist request

The receptionist's own trace (its completions + `discover_agents` +
`invoke_agent`). The invoked agent's reasoning is a separate trace (it arrives
through a fresh Spice request) — query #1 stitches them by time; see the note
below on linking them explicitly.

```sql
SELECT
    task,
    span_id,
    parent_span_id,
    execution_duration_ms                             AS ms,
    labels['model']                                   AS model,
    labels['tool']                                    AS tool,
    SUBSTRING(COALESCE(input, ''), 1, 80)             AS input_preview,
    SUBSTRING(COALESCE(captured_output, ''), 1, 80)   AS output_preview,
    error_message
FROM runtime.task_history
WHERE trace_id = (
    SELECT trace_id
    FROM runtime.task_history
    WHERE task = 'ai_chat' AND labels['model'] = 'receptionist'
    ORDER BY start_time DESC
    LIMIT 1
)
ORDER BY start_time;
```

## 6. Latency split — model time vs tool time per chat

"Was the request slow because of the model or because of a delegated agent?"

```sql
WITH per_trace AS (
    SELECT
        trace_id,
        MAX(CASE WHEN task = 'ai_chat' THEN labels['model'] END)                       AS model,
        MAX(CASE WHEN task = 'ai_chat' THEN execution_duration_ms END)                  AS total_ms,
        SUM(CASE WHEN task = 'ai_completion' THEN execution_duration_ms ELSE 0 END)     AS llm_ms,
        SUM(CASE WHEN task LIKE 'tool_use::%' THEN execution_duration_ms ELSE 0 END)    AS tool_ms
    FROM runtime.task_history
    WHERE start_time >= NOW() - INTERVAL '1 HOUR'
    GROUP BY trace_id
    HAVING MAX(CASE WHEN task = 'ai_chat' THEN 1 ELSE 0 END) = 1
)
SELECT model, COUNT(*) AS chats,
       ROUND(AVG(total_ms)) AS avg_total_ms,
       ROUND(AVG(llm_ms))   AS avg_llm_ms,
       ROUND(AVG(tool_ms))  AS avg_tool_ms
FROM per_trace
GROUP BY model
ORDER BY chats DESC;
```

## 7. Recent failures

```sql
SELECT task, labels['model'] AS model, labels['tool'] AS tool,
       SUBSTRING(error_message, 1, 160) AS error, start_time
FROM runtime.task_history
WHERE error_message IS NOT NULL
  AND start_time >= NOW() - INTERVAL '1 HOUR'
ORDER BY start_time DESC;
```

---

### Note — linking a delegation to the invoked agent's trace

The `invoke_agent` hop crosses an HTTP boundary (broker → Hermes → a fresh
Spice request), so the invoked agent's reasoning is a **separate `trace_id`**,
correlated by time (query #1). To stitch them into one tree, propagate the
W3C `traceparent` header through the broker and Hermes so the child chat
inherits the parent trace. That trace-context plumbing is the natural next
step; for the demo, the time-ordered timeline already shows the full flow.
