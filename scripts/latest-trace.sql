SELECT
    start_time,
    task,
    labels['model']        AS agent,
    labels['tool']         AS tool,
    execution_duration_ms  AS ms
FROM runtime.task_history
WHERE start_time >= NOW() - INTERVAL '10 minutes'
  AND (task = 'ai_chat' OR task LIKE 'tool_use::%')
ORDER BY start_time
