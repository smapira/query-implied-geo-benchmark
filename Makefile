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

.PHONY: help verify lint fmt test doctor doctor-online \
        page page-dry page-live page-full \
        h1 h2 h2-full geobench-dry geobench-pilot geobench \
        review-export review-apply h1-human-export h1-human-score

help:
	@printf '%s\n' \
	  'オフライン（API キー不要・費用 0）:' \
	  '  make verify              6 つの検証コマンド（ruff / format / pytest / provenance / docs / doctor）' \
	  '  make lint | fmt | test   ruff check / ruff format --check / pytest -q' \
	  '  make doctor              環境診断: 環境・設定・experiments/・機構のオフライン演習（22 項目）' \
	  '  make page-dry URL=...    ページ評価の計画だけ表示（ネットワーク・API なし）' \
	  '  make page URL=...        任意 URL のページ基本情報のみ（ページ取得だけ、0 USD）' \
	  '' \
	  'API を使う（.env の OPENAI_API_KEY だけを読む。値は表示しない）:' \
	  '  make doctor-online       オフライン確認 + 実 LLM 最小スモーク 1 回（約 $$0.03）' \
	  '  make page-live URL=...   任意 URL: QI-GEO 推定検索意図 + 生成AI検索の引用状況' \
	  '  make page-full URL=...   任意 URL: 上 + QI-GEO の情報ギャップと追記案' \
	  '  make h1                  H1 検証: クエリなしで検索意図を推定できるか（CBX 記事、約 $$0.16）' \
	  '  make h2                  H2 パイロット: 固定プール比較 5 クエリ（約 $$0.12）' \
	  '  make h2-full             H2 本実験: 17 クエリ × 12 手法（約 $$1.31）' \
	  '  make geobench-dry        GEO-Bench 再現の設定検証' \
	  '  make geobench-pilot      GEO-Bench 再現の小規模確認（3 件、約 $$0.86）' \
	  '  make geobench            GEO-Bench 再現の本実行（30 件、約 $$4.16）' \
	  '  make review-export RUN_ID=...   保護セクション編集のレビューキューを書き出す' \
	  '  make review-apply RUN_ID=...    承認済み（approve）の追記を候補文書に適用' \
	  '  make h1-human-export RUN_ID=... REVIEWER=1   H1 の人手判定シート（盲検 CSV と候補一覧）' \
	  '  make h1-human-score RUN_ID=...   記入済み 2 名分のシートからカバレッジ・Cohen κ を集計' \
	  '' \
	  'Options: QUERIES=file.yaml  EXTRA="--heading-baseline"  RUN_ID=<run_id>  REVIEWER=1|2' \
	  'Docs: docs/owner-runbook.md'

verify:
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(UV) run pytest -q
	$(PYTHON) tools/verify_provenance.py
	$(PYTHON) tools/check_docs_consistency.py
	$(PYTHON) tools/doctor.py

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .

fmt:
	$(UV) run ruff format .

test:
	$(UV) run pytest -q

doctor:
	$(PYTHON) tools/doctor.py

doctor-online:
	@key=$$(grep -m1 '^OPENAI_API_KEY=' .env 2>/dev/null | cut -d= -f2-); \
	if [ -z "$$key" ]; then echo 'OPENAI_API_KEY not found in .env'; exit 1; fi; \
	OPENAI_API_KEY="$$key" $(PYTHON) tools/doctor.py --online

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

h1-human-score:
	@test -n "$(RUN_ID)" || { echo 'usage: make h1-human-score RUN_ID=20261221T...'; exit 1; }
	$(PYTHON) benchmarks/live/qi_geo_h1_human.py score --run-id "$(RUN_ID)"
