# Convenience targets for the agent-invocation demo.
#
# spiced runs on the HOST (v2.0.1, models-enabled). The supporting agent
# platforms + MCP broker run in docker compose. Typical flow:
#
#   cp .env.example .env           # add your OPENAI_API_KEY
#   make up                        # build broker + start the 3 Hermes agents
#   make spice                     # start spiced on the host (foreground)
#   # then open the Hermes portal → http://localhost:9119  (sign in: demo / demo)
#   make demo                      # OR drive a guest request via the scripted API
#   make trace                     # see the cross-agent call graph in task_history

ifneq (,$(wildcard ./.env))
  include .env
  export
endif

# spiced ports. Override (e.g. in .env) if 8090/50051 are already in use —
# compose reads the same SPICE_HTTP_PORT so the agent containers follow.
SPICE_HTTP_PORT ?= 8090
SPICE_FLIGHT_PORT ?= 50051

SPICE_API_KEY ?= demo-key

.PHONY: up down spice logs demo trace portal clean

up:
	docker compose up -d --build

down:
	docker compose down

spice:
	spice run --http-endpoint 127.0.0.1:$(SPICE_HTTP_PORT) --flight-endpoint 127.0.0.1:$(SPICE_FLIGHT_PORT)

logs:
	docker compose logs -f

demo:
	./demo.sh

# Open the receptionist's Hermes portal (the production-like entry).
portal:
	@echo "Hermes portal → http://localhost:9119   (sign in: demo / demo)"
	@open http://localhost:9119 2>/dev/null || true

# Print the most recent cross-agent conversation from task_history.
trace:
	@curl -s http://127.0.0.1:$(SPICE_HTTP_PORT)/v1/sql \
	  -H "X-API-Key: $(SPICE_API_KEY)" -H 'Content-Type: text/plain' \
	  --data-binary "$$(cat scripts/latest-trace.sql)" | jq -r '.[] | [.start_time, .task, (.agent//"-"), (.tool//"-"), .ms] | @tsv' | column -t -s '	'

clean: down
	rm -rf .spice
