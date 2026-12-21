# Command shortcuts for query-implied-geo-benchmark.
# Run `make` for the list. Targets that call the API read OPENAI_API_KEY
# from the repository `.env`; the key value is never printed.
#
# Examples:
#   make page URL=https://example.com/page
#   make page-live URL=https://example.com/page
#   make page-full URL=https://example.com/page EXTRA="--heading-baseline"

UV ?= uv
PYTHON ?= $(UV) run python
URL ?=
QUERIES ?=
EXTRA ?=
RUN_ID ?=
REVIEWER ?=

# Build the page_report flags shared by the page targets.
QUERIES_FLAG = $(if $(QUERIES),--queries "$(QUERIES)",)
PAGE_FLAGS = $(QUERIES_FLAG) $(EXTRA)

.DEFAULT_GOAL := help

.PHONY: help verify lint fmt test owner-check owner-check-online \
        page page-dry page-live page-full \
        h1 h2 h2-full geobench-dry geobench-pilot geobench \
        review-export review-apply h1-human-export

help:
	@printf '%s\n' \
	  'Offline (no API key, 0 USD):' \
	  '  make verify                 run the 6 verification commands' \
	  '  make lint | fmt | test      ruff check / ruff format --check / pytest -q' \
	  '  make owner-check            owner_check (offline, 22 items)' \
	  '  make page-dry URL=...       show the page_report plan (no network)' \
	  '  make page URL=...           page facts only (fetches the page, 0 USD)' \
	  'API (reads OPENAI_API_KEY from .env):' \
	  '  make owner-check-online     real LLM minimal smoke once (~0.03 USD)' \
	  '  make page-live URL=...      QI-GEO estimated intents + citation check' \
	  '  make page-full URL=...      page-live + QI-GEO gaps and edit proposals' \
	  '  make h1 | h2 | h2-full      H1 pilot / H2 pilot / H2 full run' \
	  '  make geobench-dry | geobench-pilot | geobench   GEO-Bench reproduction' \
	  '  make review-export RUN_ID=... | review-apply RUN_ID=...' \
	  '  make h1-human-export RUN_ID=... REVIEWER=1' \
	  'Options: QUERIES=file.yaml  EXTRA="--heading-baseline"' \
	  'Docs: docs/owner-runbook.md'

verify:
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(UV) run pytest -q
	$(PYTHON) tools/verify_provenance.py
	$(PYTHON) tools/check_docs_consistency.py
	$(PYTHON) tools/owner_check.py

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .

fmt:
	$(UV) run ruff format .

test:
	$(UV) run pytest -q

owner-check:
	$(PYTHON) tools/owner_check.py

owner-check-online:
	@key=$$(grep -m1 '^OPENAI_API_KEY=' .env 2>/dev/null | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo 'OPENAI_API_KEY not found in .env'; exit 1; fi; \
	OPENAI_API_KEY="$$key" $(PYTHON) tools/owner_check.py --online

page:
	@test -n "$(URL)" || { echo 'usage: make page URL=https://example.com/page'; exit 1; }
	$(PYTHON) benchmarks/live/page_report.py --url "$(URL)"

page-dry:
	@test -n "$(URL)" || { echo 'usage: make page-dry URL=https://example.com/page'; exit 1; }
	$(PYTHON) benchmarks/live/page_report.py --url "$(URL)" --live --optimize --dry-run

page-live:
	@test -n "$(URL)" || { echo 'usage: make page-live URL=https://example.com/page [QUERIES=...]'; exit 1; }
	@key=$$(grep -m1 '^OPENAI_API_KEY=' .env 2>/dev/null | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo 'OPENAI_API_KEY not found in .env'; exit 1; fi; \
	OPENAI_API_KEY="$$key" $(PYTHON) benchmarks/live/page_report.py --url "$(URL)" --live $(PAGE_FLAGS)

page-full:
	@test -n "$(URL)" || { echo 'usage: make page-full URL=https://example.com/page [QUERIES=...]'; exit 1; }
	@key=$$(grep -m1 '^OPENAI_API_KEY=' .env 2>/dev/null | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo 'OPENAI_API_KEY not found in .env'; exit 1; fi; \
	OPENAI_API_KEY="$$key" $(PYTHON) benchmarks/live/page_report.py --url "$(URL)" --live --optimize $(PAGE_FLAGS)

h1:
	@key=$$(grep -m1 '^OPENAI_API_KEY=' .env 2>/dev/null | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo 'OPENAI_API_KEY not found in .env'; exit 1; fi; \
	OPENAI_API_KEY="$$key" $(PYTHON) benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1.yaml

h2:
	@key=$$(grep -m1 '^OPENAI_API_KEY=' .env 2>/dev/null | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo 'OPENAI_API_KEY not found in .env'; exit 1; fi; \
	OPENAI_API_KEY="$$key" $(PYTHON) benchmarks/live/pool_runner.py --config configs/live-cbx-qi-geo.yaml

h2-full:
	@key=$$(grep -m1 '^OPENAI_API_KEY=' .env 2>/dev/null | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo 'OPENAI_API_KEY not found in .env'; exit 1; fi; \
	OPENAI_API_KEY="$$key" $(PYTHON) benchmarks/live/pool_runner.py --config configs/live-cbx-full-pool.yaml

geobench-dry:
	$(PYTHON) benchmarks/runner.py --config configs/geobench-qi-geo.yaml --dry-run

geobench-pilot:
	@key=$$(grep -m1 '^OPENAI_API_KEY=' .env 2>/dev/null | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo 'OPENAI_API_KEY not found in .env'; exit 1; fi; \
	OPENAI_API_KEY="$$key" $(PYTHON) benchmarks/runner.py --config configs/geobench-qi-geo.yaml --limit 3

geobench:
	@key=$$(grep -m1 '^OPENAI_API_KEY=' .env 2>/dev/null | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo 'OPENAI_API_KEY not found in .env'; exit 1; fi; \
	OPENAI_API_KEY="$$key" $(PYTHON) benchmarks/runner.py --config configs/geobench-qi-geo.yaml

review-export:
	@test -n "$(RUN_ID)" || { echo 'usage: make review-export RUN_ID=20261221T...'; exit 1; }
	$(PYTHON) benchmarks/live/qi_geo_review.py export --run-id "$(RUN_ID)"

review-apply:
	@test -n "$(RUN_ID)" || { echo 'usage: make review-apply RUN_ID=20261221T...'; exit 1; }
	$(PYTHON) benchmarks/live/qi_geo_review.py apply --run-id "$(RUN_ID)"

h1-human-export:
	@test -n "$(RUN_ID)" || { echo 'usage: make h1-human-export RUN_ID=20261221T... REVIEWER=1'; exit 1; }
	@test -n "$(REVIEWER)" || { echo 'usage: make h1-human-export RUN_ID=20261221T... REVIEWER=1'; exit 1; }
	$(PYTHON) benchmarks/live/qi_geo_h1_human.py export --run-id "$(RUN_ID)" --reviewer "$(REVIEWER)"
