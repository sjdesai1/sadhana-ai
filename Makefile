# Shortcuts. Each target is just the docker / python command written next to it.
.PHONY: setup up down reset ps logs test lint check format cov typecheck audit upgrade economics dagster sim sync db models optimize outreach evals report huddle digest market rebook demo demo-serve

setup:          ## one-time: create .env, the local Python environment and the git hooks
	@test -f .env || cp .env.example .env
	uv sync --extra dev
	uv run pre-commit install

up:             ## build and start the whole stack
	docker compose up -d --build --remove-orphans

down:           ## stop the stack, keep data
	docker compose down

reset:          ## stop the stack and DELETE all data
	docker compose down -v

ps:             ## show service status
	docker compose ps

logs:           ## follow logs (make logs s=dagster for one service)
	docker compose logs -f $(s)

test:           ## unit tests
	uv run pytest -q

lint:
	uv run ruff check .

check:          ## run before every push: lint + format + tests (CI runs the same)
	uv run ruff check . && uv run ruff format --check . && uv run pytest -q

format:         ## auto-format the code
	uv run ruff format . && uv run ruff check --fix .

cov:            ## tests with a coverage report
	uv run pytest -q --cov --cov-report=term-missing:skip-covered

typecheck:      ## static type check (report only for now)
	uv run pyright

audit:          ## known vulnerabilities in the locked dependencies
	uv export --frozen --no-hashes --no-emit-project > requirements-locked.txt && \
	uvx pip-audit -r requirements-locked.txt --no-deps --disable-pip

upgrade:        ## upgrade Python dependencies within their pins, then review the uv.lock diff in a PR
	uv lock --upgrade && uv sync --extra dev

# ---- milestone 1: economics ----
economics:      ## build economics tables for every office into outputs/ (make economics o=solo_manhattan for one)
	uv run python -m sadhana.economics $(o)

dagster:        ## Dagster UI locally at http://localhost:3000 without Docker
	uv run dagster dev

# ---- milestone 2: simulator ----
sim:            ## synthetic patients for every office into outputs/<office>/sim (make sim o=solo_manhattan seed=7)
	uv run python -m sadhana.simulator $(o) --seed $(or $(seed),42)

# ---- milestone 3: data layer and sync ----
sync:           ## load make sim output into Postgres, one schema per office (make up first; make sync o=solo_manhattan)
	uv run python -m sadhana.sync $(o)

db:             ## open a SQL prompt on the local database
	docker compose exec postgres psql -U sadhana sadhana

# ---- milestone 5: nightly models ----
models:         ## train, test and score the models for every synced office (make sync first)
	uv run python -m sadhana.models $(o)

# ---- milestone 6: optimizer ----
optimize:       ## plan the next two weeks: who to offer each open slot, which visits are at risk (make models first)
	uv run python -m sadhana.optimizer $(o)

# ---- milestone 7: agents ----
outreach:       ## simulated outreach pilot: messages, replies, opt-outs, then the measured lift (make optimize first)
	uv run python -m sadhana.agents $(o)

# ---- milestone 8: evals ----
evals:          ## the scorecard: simulate every office and scenario, run the whole product, grade it (slow, about 10 min)
	uv run python -m sadhana.evals $(o)

# ---- stage 1 item 5: market ----
market:         ## the office's market from free public sources (needs the internet; make market offline=1 to rebuild)
	uv run python -m sadhana.market $(o) $(if $(offline),--offline,)

# ---- milestone 9: reports ----
huddle:         ## the morning huddle sheet for the next booked day (make models first for risk flags)
	uv run python -m sadhana.practice $(o)

digest:         ## the weekly owner digest and postcard list (make digest end=2026-11-08; make outreach first for Sadhana's week)
	uv run python -m sadhana.practice.digest $(o) $(if $(end),--end $(end),)

rebook:         ## move every visit when a provider is out or the office closes (make rebook o=group_queens date=2026-11-05 provider=H2)
	uv run python -m sadhana.agents.rebooking $(o) --date $(date) $(if $(provider),--provider $(provider),)

report:         ## the monthly office report and the return on Sadhana (make outreach first)
	uv run python -m sadhana.reports $(o)

# ---- stage 1: demo mode ----
demo:           ## the whole product on the demo offices, then a start page: outputs/demo/index.html (make up first; make demo o=solo_small_uws)
	uv run python -m sadhana.demo $(o)

demo-serve:     ## serve the demo pages on this machine only: http://127.0.0.1:8001/demo/index.html (make demo first)
	@echo "open http://127.0.0.1:8001/demo/index.html  (Ctrl+C to stop)"
	uv run python -m http.server 8001 --bind 127.0.0.1 --directory outputs
