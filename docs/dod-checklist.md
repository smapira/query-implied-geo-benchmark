# Definition of Done チェックリスト

| 項目 | 値 |
|---|---|
| 対象 | `documents/plan.md` §12 の Definition of Done 15 項目 |
| 確認日 | 2026-12-20（テスト件数と QI-GEO 実装状況を 2026-12-21 に更新。次期検証 #17〜#22・恒久対応 #30〜#34 の完了に伴う件数の再確認も 2026-12-21。DoD 15 項目の判定は変えない） |
| 対象スケジュール | `documents/schedule.md` E1〜E21（E21 / `docs/implementation-plan.md` T6-4） |
| 実装計画 | `docs/implementation-plan.md` |
| 判定結果 | 15 項目すべて達成（既知の制約・残課題は §3） |

---

## 1. 判定方法

- 判定は **達成 / 一部 / 未達** の 3 段階とする。
- 各項目の根拠は、実際のファイル・テスト名・実行記録（`run_id`）・実行コマンドの結果で示す。
- 検証コマンド（2026-12-21 実行。QI-GEO 実装フェーズ issue #8〜#16・次期検証 issue #17〜#22・恒久対応 issue #30〜#34・オンライン確認 `--online`・汎用ページ評価 `page_report.py` のテスト追加後。DoD の判定は E1〜E21 完了時点のまま変えない）:
  - `uv run ruff check .` → All checks passed!
  - `uv run ruff format --check .` → **108 files already formatted**
  - `uv run pytest -q` → **967 passed**（`tests/unit/` 950 件 + `tests/integration/` 17 件、テストファイル 41 件（unit 39 + integration 2））
  - `uv run python tools/verify_provenance.py` → `OK: vendored files under ... match ...`（exit 0）
  - `uv run python tools/check_docs_consistency.py` → `OK: 15 documents checked, 0 violations`（exit 0）
  - `uv run python tools/owner_check.py` → 結果 ✅ 22 / ❌ 0 / ⏭ 0（exit 0）

---

## 2. DoD 15 項目の達成状況

| # | DoD 項目（`documents/plan.md` §12） | 判定 | 主な根拠 |
|---|---|---|---|
| 1 | 上流リポジトリのソースコード調査が完了している | 達成 | `docs/upstream-audit.md` |
| 2 | 取り込み方式と採用理由が記録されている | 達成 | `docs/adr/0001-upstream-integration.md`, `docs/upstream-integration.md` |
| 3 | 上流のコミットハッシュが固定されている | 達成 | `third_party/geo_optim/UPSTREAM.md`, `src/qigeo/manifest.py` |
| 4 | ライセンスと著作権表示が維持されている | 達成 | `third_party/geo_optim/LICENSE`, `THIRD_PARTY_NOTICES.md`, `tests/unit/test_provenance.py` |
| 5 | 依存関係が固定されている | 達成 | `pyproject.toml`, `uv.lock`, `.python-version`, `docs/reproduction-protocol.md` §2.6 |
| 6 | GEO-Bench を読み込める | 達成 | `benchmarks/datasets/geobench.py`, `tests/unit/test_geobench.py`, E19 実行記録 |
| 7 | 未最適化ベースラインを実行できる | 達成 | `src/qigeo/optimizers/identity.py`, `configs/*.yaml`, 統合テスト, E19 実行記録 |
| 8 | 既存 GEO 手法を実行できる | 達成 | `src/qigeo/optimizers/original_geo.py`, `tests/unit/test_original_geo.py`, E19 実行記録 |
| 9 | 引用率および評価指標を算出できる | 達成 | `benchmarks/evaluators/citation.py`, `benchmarks/metrics/*.py`, 各指標テスト, E19/E20 実行記録 |
| 10 | 独自アルゴリズムを追加できる | 達成 | `src/qigeo/optimizers/base.py`, `registry.py`, `src/qigeo/optimizers/qi_geo/`, `tests/unit/test_optimizer_*.py`, `tests/unit/test_qi_geo*.py` |
| 11 | 評価用クエリのデータリークを防止できる | 達成 | `src/qigeo/optimizers/base.py`, `tests/unit/test_optimizer_interface.py` |
| 12 | 単体テストが通過している | 達成 | `uv run pytest -q` 967 passed（2026-12-21 時点） |
| 13 | 実験条件と結果を保存できる | 達成 | `src/qigeo/manifest.py`, `benchmarks/runner.py`, E19/E20 実行記録 |
| 14 | README にセットアップと実行方法が記載されている | 達成 | `README.md` §11〜§14 |
| 15 | 原論文・上流実装との差異が明文化されている | 達成 | `README.md` §14, `docs/upstream-integration.md`, `docs/implementation-plan.md` §3 / T4-4 |

### 2.1 上流リポジトリのソースコード調査が完了している

- 判定: **達成**
- 根拠:
  - `docs/upstream-audit.md`（§1〜§18: リポジトリ基本情報、ディレクトリ構成、エントリーポイント、依存関係、入出力形式、評価指標、LLM API 呼び出し箇所、キャッシュ機構、独自アルゴリズム登録方法、テストコード、既知不具合、論文との対応、ライセンス、ExtendedGEOBench、SHA-256 を実コードに基づき記録）
  - `docs/adr/0001-upstream-integration.md` §1（F1〜F9 の事実整理）
  - 上流の実測値（`docs/upstream-audit.md` §7.3）は `tests/unit/test_upstream_metrics.py` のゴールデンテスト・`tests/unit/test_upstream_prompts.py` の照合テストで固定されている

### 2.2 取り込み方式と採用理由が記録されている

- 判定: **達成**
- 根拠:
  - `docs/adr/0001-upstream-integration.md`（Accepted 2026-12-20。Fork / Submodule / Vendoring / Adapter / Reimplementation の比較、選択的 Vendoring + Adapter の採用理由、不採用理由、見直し条件）
  - `docs/upstream-integration.md`（`documents/plan.md` §6 の 8 機能の判定、除外ファイル、vendored ファイル一覧、変更種別）
  - `docs/implementation-plan.md` §1〜§3、T2-4

### 2.3 上流のコミットハッシュが固定されている

- 判定: **達成**
- 根拠:
  - 固定コミット `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` を `third_party/geo_optim/UPSTREAM.md` の全 vendored ファイル行に記録
  - `src/qigeo/manifest.py` の `UPSTREAM_COMMIT` 定数と、`manifest.json` の `upstream_commit` フィールド
  - `docs/upstream-integration.md`、`docs/adr/0001-upstream-integration.md`、`THIRD_PARTY_NOTICES.md` に同一コミットを記載
  - テスト: `tests/unit/test_manifest.py::test_collect_environment_uses_repo_root_uv_lock_and_upstream_constant`、`tests/integration/test_runner.py`（`manifest["upstream_commit"] == UPSTREAM_COMMIT`）、`tests/integration/test_smoke.py`（同）
  - 実行記録: E19 `20261220T155222Z-37b30cd1` の `manifest.json` に `upstream_commit` を記録（`docs/reproduction-protocol.md` §6.1）

### 2.4 ライセンスと著作権表示が維持されている

- 判定: **達成**
- 根拠:
  - `third_party/geo_optim/LICENSE`（上流 `LICENSE` とバイト一致。SHA-256 `1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6`）
  - `THIRD_PARTY_NOTICES.md`（上流 URL・固定コミット・Apache-2.0・著者・取得日・変更の明示・データセットの扱い）
  - `third_party/geo_optim/UPSTREAM.md`（全 vendored ファイルの `modification`・SHA-256・変更履歴）
  - コマンド: `uv run python tools/verify_provenance.py` → exit 0
  - テスト: `tests/unit/test_provenance.py` の 4 件（`test_verify_provenance_exits_zero_for_all_vendored_files`, `test_verify_provenance_exits_one_for_modified_file`, `test_vendored_license_matches_upstream_sha256`, `test_third_party_notices_records_attribution_and_modifications`）
- 補足: 上流 `LICENSE` の著作権者行は未記入テンプレートのため、git 履歴と BibTeX を根拠に著者を記載している（`docs/adr/0001-upstream-integration.md` §6）。データセット（CC BY-SA 4.0）はリポジトリに含めない。

### 2.5 依存関係が固定されている

- 判定: **達成**
- 根拠:
  - `pyproject.toml`（`requires-python = ">=3.12,<3.13"`、`dependencies` / `dev` グループ）、`uv.lock`、`.python-version`（`3.12`）
  - `uv sync --locked` が成功（Python 3.12.13、44 packages）
  - `src/qigeo/manifest.py` が `python_version` と `uv_lock_sha256` を `manifest.json` に記録
  - テスト: `tests/unit/test_manifest.py`（`test_collect_environment_uses_repo_root_uv_lock_and_upstream_constant` ほか 7 件）、`tests/integration/test_runner.py`
  - 実行環境と固定バージョン: `docs/reproduction-protocol.md` §2.6（uv 0.12.8、`uv.lock` SHA-256 `92ec7f74…`、nltk 3.10.4 / datasets 5.2.0 / openai 3.74.1 等）

### 2.6 GEO-Bench を読み込める

- 判定: **達成**
- 根拠:
  - `benchmarks/datasets/geobench.py`（`load_geobench`、revision 固定 `d60a5051227ab4b7e8f63429a3d25a574a827f9f`、`BenchItem` / `Source`、`DatasetUnavailableError`）
  - テスト: `tests/unit/test_geobench.py` の 10 件（合成フィクスチャでネットワーク不要。`test_offline_load_uses_local_hf_cache_if_present`, `test_network_failure_raises_dataset_unavailable` など）
  - 実データ: E19 実行 `20261220T155222Z-37b30cd1` で `test:776`（sources 5 件、`target_index: 0`）を読み込み（`docs/reproduction-protocol.md` §2.1, §6.1）
- 制約: 初回は約 87.6 MB のダウンロード、またはローカル HF キャッシュが必要。データ内容（CC BY-SA 4.0）はコミットしない。ローカル HF キャッシュが無い環境では、実データを使う結合テストはスキップされる（`docs/reproduction-protocol.md` §4）。

### 2.7 未最適化ベースラインを実行できる

- 判定: **達成**
- 根拠:
  - `src/qigeo/optimizers/identity.py`（`identity` オプティマイザ、LLM 呼び出し 0 回）
  - `configs/smoke.yaml` / `configs/real-smoke.yaml` の `optimizers` に `identity` を含む
  - テスト: `tests/unit/test_optimizer_registry.py::test_identity_optimizer_preserves_text_and_source_id`, `::test_identity_optimizer_makes_no_llm_calls`、`tests/integration/test_smoke.py`（5 件）、`tests/integration/test_runner.py`（12 件）
  - 実行記録: E19 `20261220T155222Z-37b30cd1` の `results.jsonl` step 2 に未最適化の回答 5 本を記録（API 1 回、5,535 prompt / 1,245 completion tokens）

### 2.8 既存 GEO 手法を実行できる

- 判定: **達成**
- 根拠:
  - `src/qigeo/optimizers/original_geo.py`（上流 9 手法のプロンプトを利用）、`src/qigeo/adapters/code_fence.py`（上流 `get_summary` のロジック移植）
  - `src/qigeo/optimizers/registry.py` に `original_geo_*` 9 件を登録
  - テスト: `tests/unit/test_original_geo.py` の 11 件（`test_nine_original_geo_optimizers_are_registered`, `test_method_uses_vendored_prompt_with_document_summary` など）、`tests/unit/test_optimizer_registry.py::test_list_optimizers_matches_complete_expected_set`、`tests/unit/test_upstream_prompts.py` の 9 件
  - 実行記録: E19 実 LLM 最小スモークで `original_geo_statistics_addition` を実行（`run_id: 20261220T155222Z-37b30cd1`、API 1 回、1,547 prompt / 1,427 completion tokens、`docs/reproduction-protocol.md` §6.1）

### 2.9 引用率および評価指標を算出できる

- 判定: **達成**
- 実装:
  - 引用抽出: `benchmarks/evaluators/citation.py`（修正版）、`src/qigeo/adapters/upstream_metrics.py`（上流互換）
  - Citation Rate: `benchmarks/metrics/citation_rate.py`
  - 客観指標: `benchmarks/metrics/objective.py`（`paper` / `legacy_upstream`）
  - 派生指標: `benchmarks/metrics/derived.py`（Mean Gain / WTR / WCP / DR）
  - 主観指標: `benchmarks/metrics/subjective.py`（G-Eval 7 観点、既定無効）
  - 費用・時間: `benchmarks/metrics/cost.py`、`configs/pricing.yaml`、`manifest.json` / `results.jsonl`
- テスト:
  - `tests/unit/test_citation.py`（13 件）、`tests/unit/test_citation_rate.py`（13 件）
  - `tests/unit/test_objective_metrics.py`（9 件。`test_word_count_impression_matches_paper_equation`, `test_pawc_matches_paper_equation`, `test_legacy_upstream_mode_returns_upstream_values` など）
  - `tests/unit/test_derived_metrics.py`（7 件）、`tests/unit/test_subjective.py`（16 件）、`tests/unit/test_cost.py`（10 件）、`tests/unit/test_upstream_metrics.py`（6 件）
- 実行記録: E19 / E20 の `results.jsonl` に `evaluation`（`citation_rate` / `word_count_impression` / `pawc`）と `comparison` / `derived_metrics` を記録（`docs/reproduction-protocol.md` §6.1, §7.2）。E19 の `paper` モード値は baseline `citation_rate: 1.0`, `word_count_impression: 0.25685`, `pawc: 0.19177`、optimized `1.0`, `0.16770`, `0.11983`（m=1 の参考値）。
- 制約: 主観指標（G-Eval）は既定無効（U9、`configs/default.yaml`）。issue #33 で `benchmarks/runner.py` は `subjective.enabled: true`（対象文書を 7 観点 × `n` 回答 × 2 条件、`subjective.max_items` で先頭 N 件に限定）を受け付けるようにした。README §5 の Mention Rate / Factual Accuracy / Semantic Preservation はスコープ外（U11）。

### 2.10 独自アルゴリズムを追加できる

- 判定: **達成**
- 根拠:
  - `src/qigeo/optimizers/base.py`（`Document`, `OptimizationContext`, `Optimizer` Protocol）、`src/qigeo/optimizers/registry.py`（`register_optimizer`, `get_optimizer`, `list_optimizers`）
  - 登録済み: `identity`、`original_geo_*` 9 件、`generic_llm`、`qi_geo`（計 12 件）
  - テスト: `tests/unit/test_optimizer_interface.py`（7 件）、`tests/unit/test_optimizer_registry.py`（9 件。`test_list_optimizers_matches_complete_expected_set`）、`tests/unit/test_generic_llm.py`（6 件）、`tests/unit/test_qi_geo.py`（8 件。`test_list_optimizers_still_has_twelve_including_qi_geo`、`test_qi_geo_is_registered_without_arguments` など）
- 補足: QI-GEO 本体は QI-GEO 実装フェーズ（issue #8〜#10・#15・#16）で `src/qigeo/optimizers/qi_geo/` に実装済み（段階 01〜08、ガードレール、診断）。`documents/plan.md` §9 は Phase 5 時点のスコープ記述で、QI-GEO 実装フェーズで本体を追加した。DoD 項目 10 の達成判定は変えない。検証記録は `docs/live-validation-protocol.md` §11 と `documents/qi-geo-checklist.md`。

### 2.11 評価用クエリのデータリークを防止できる

- 判定: **達成**
- 根拠:
  - `src/qigeo/optimizers/base.py`: `OptimizationContext` に `query` フィールドを持たず、`Optimizer.optimize(document, context)` のシグネチャに評価クエリを渡さない
  - テスト: `tests/unit/test_optimizer_interface.py::test_optimizer_optimize_signature_has_no_evaluation_query_argument`, `::test_optimization_context_fields_exclude_query`, `::test_optimizer_call_arguments_do_not_contain_evaluation_query`, `::test_llm_optimizer_prompt_does_not_contain_evaluation_query`
  - テスト: `tests/unit/test_qi_geo.py::test_qi_geo_class_and_config_have_no_query_accepting_member`、`tests/unit/test_qi_geo.py::test_evaluation_query_is_absent_from_optimize_arguments_and_prompts`、`tests/unit/test_qi_geo_edits.py::test_full_pipeline_prompts_and_arguments_exclude_evaluation_query`
  - 実行記録: E19 `20261220T155222Z-37b30cd1` の最適化プロンプトに評価クエリが含まれない（`docs/reproduction-protocol.md` §2.4、`docs/real-smoke-cost-estimate.md` §2）

### 2.12 単体テストが通過している

- 判定: **達成**
- 根拠: `uv run pytest -q` → **967 passed**（2026-12-21、Python 3.12.13）
  - `tests/unit/`: 950 件（39 ファイル）
  - `tests/integration/`: 17 件（`tests/integration/test_smoke.py` 5 件、`tests/integration/test_runner.py` 12 件）
- テストファイル一覧（`tests/unit/`、39 ファイル）:
  - `test_answer_generator.py`, `test_citation_rate.py`, `test_citation.py`, `test_code_fence.py`, `test_cost.py`, `test_derived_metrics.py`, `test_docs_consistency.py`, `test_generic_llm.py`, `test_geobench.py`, `test_live_article.py`, `test_live_pool.py`, `test_live_qi_geo_h1.py`, `test_live_qi_geo_h1_human.py`, `test_live_qi_geo_review.py`, `test_live_queries.py`, `test_live_runner.py`, `test_llm_cache.py`, `test_llm_client.py`, `test_manifest.py`, `test_objective_metrics.py`, `test_optimizer_interface.py`, `test_optimizer_registry.py`, `test_original_geo.py`, `test_owner_check.py`, `test_page_report.py`, `test_provenance.py`, `test_qi_geo_blocks.py`, `test_qi_geo_config.py`, `test_qi_geo_edits.py`, `test_qi_geo_graph_stages.py`, `test_qi_geo_integration.py`, `test_qi_geo_stages.py`, `test_qi_geo.py`, `test_runner_config.py`, `test_smoke.py`, `test_subjective.py`, `test_upstream_metrics.py`, `test_upstream_prompts.py`, `test_web_search_client.py`
  - うち `test_live_article.py` / `test_live_pool.py` / `test_live_queries.py` / `test_live_runner.py` / `test_web_search_client.py` の 5 ファイルはライブ検証（issue #1〜#4）で、`test_live_qi_geo_h1.py` / `test_qi_geo*.py` の 8 ファイルは QI-GEO 実装フェーズ（issue #8〜#16）で、`test_live_qi_geo_h1_human.py` / `test_live_qi_geo_review.py` の 2 ファイルは次期検証（issue #20・#21）で、`test_docs_consistency.py` / `test_owner_check.py` の 2 ファイルは恒久対応（issue #30・#31）で追加した。DoD の判定自体はテスト追加の前後で変わらない。
- `tests/integration/test_smoke.py` の 5 件: `test_smoke_config_matches_t6_1_requirements`, `test_smoke_cli_creates_manifest_and_results`, `test_smoke_cli_makes_zero_external_network_requests`, `test_smoke_results_cover_all_phase6_steps`, `test_smoke_fake_llm_two_runs_produce_identical_results`
- 補足: テストはネットワーク不要で実行できる。GEO-Bench のローカルキャッシュが無い環境では、実データを使う結合テストはスキップされる（`docs/reproduction-protocol.md` §4）。

### 2.13 実験条件と結果を保存できる

- 判定: **達成**
- 根拠:
  - `src/qigeo/manifest.py`（`MANIFEST_FIELDS` 18 項目 + 失敗時 `error`、アトミック書き込み）、`benchmarks/runner.py`（`experiments/<run_id>/manifest.json` と `results.jsonl`、step 1〜8）
  - テスト: `tests/unit/test_manifest.py`（7 件。`test_initial_repo_without_commit_reports_none_sha_and_dirty_true`, `test_write_manifest_writes_json_atomically` など）、`tests/integration/test_runner.py`（12 件）、`tests/integration/test_smoke.py`（5 件）
  - 実行記録: E19 `20261220T155222Z-37b30cd1`（manifest + 19 レコード）、E20 Run 1 `20261220T160029Z-8e460ee7`、Run 2 `20261220T160051Z-0aaf8cc0`、キャッシュ再実行 `20261220T160112Z-266986ef`（`docs/reproduction-protocol.md` §6, §7）
- 補足: `experiments/` は `.gitignore` 対象であり、結果・キャッシュはコミットしない。初回コミット前のため E19/E20 の `manifest.json` は `git_sha: null`、`dirty: true` である。

### 2.14 README にセットアップと実行方法が記載されている

- 判定: **達成**
- 根拠:
  - `README.md` §11（`.python-version` と Python 3.12、`uv sync --locked`、`punkt_tab` 取得、GEO-Bench の初回ダウンロードとオフライン利用）
  - `README.md` §12（テスト・lint、プロヴェナンス検証、Fake LLM スモーク、実 LLM 最小スモークの環境変数設定・モデル/単価確認・実行コマンド・費用見積り参照）
  - `README.md` §13（リポジトリ構成、主要ドキュメントへのリンク）、§14（差異・制約）
  - 手順の動作確認: `uv run python benchmarks/runner.py --config configs/smoke.yaml` 相当は `tests/integration/test_smoke.py` で検証。実 LLM 手順は `docs/reproduction-protocol.md` §3 と E19/E20 の記録で検証。

### 2.15 原論文・上流実装との差異が明文化されている

- 判定: **達成**
- 根拠:
  - `README.md` §14（統合方式、`paper` / `legacy_upstream`、C9〜C11、引用抽出、主観指標、QI-GEO 実装（`src/qigeo/optimizers/qi_geo/`、段階 01〜08、追記型局所編集、ガードレール）、データリーク防止、その他の制約）
  - `docs/upstream-integration.md`（8 機能の判定、除外ファイル、vendored ファイル一覧、変更種別）
  - `docs/implementation-plan.md` §3（C1〜C11）、T4-4（`paper` と `legacy_upstream` の数値例）、§10（U1〜U11）
  - `docs/upstream-audit.md` §7（上流指標と論文式の比較・実測値）、§12（既知不具合）
  - `docs/reproduction-protocol.md` §2.5（指標定義の対比表）
  - 差分を固定するテスト: `tests/unit/test_objective_metrics.py::test_legacy_upstream_mode_returns_upstream_values`, `tests/unit/test_citation.py::test_bracket_comma_form_is_recognized_by_corrected_but_not_legacy`, `tests/unit/test_citation.py::test_zero_citation_is_recorded_invalid_and_ignored`, `tests/unit/test_citation.py::test_out_of_range_citation_is_invalid_with_n_sources` など

---

## 3. 既知の制約・残課題

- **初回コミット前の Git 状態**: `manifest.json` の `git_sha` は `null`、`dirty` は `true`。初回コミット後に 40 桁のコミット SHA が記録される。再現時は `git_sha` / `dirty` / `uv_lock_sha256` / `dataset_revision` / `upstream_commit` / `config` を照合する（`docs/reproduction-protocol.md` §2.7, §7.4）。
- **単価はサンプル・要確認**: `configs/pricing.yaml` の `gpt-5.4-mini` / `gpt-5.4-mini-2026-03-17` の単価は 2026-12-20 時点のサンプル値。`web_search` は #17 で `web_search_per_1000_calls_usd: 10.00`（確認日 2026-12-21 UTC、`gpt-5.4-mini` 固有料率は未公表のため GA `web_search` の既定料金を前提）を追加し、呼び出し回数と費用を記録する。実際の請求額は利用するエンドポイントの価格ページで確認し、必要なら単価表と `docs/real-smoke-cost-estimate.md` を更新する。単価未登録のまま課金トークンが発生すると `cost_usd` は `null` になる（警告あり）。
- **QI-GEO 本体**: QI-GEO 実装フェーズ（issue #8〜#10・#15・#16）で `src/qigeo/optimizers/qi_geo/` に段階 01〜08 を実装済み（`documents/plan.md` §9 は Phase 5 時点のスコープ記述）。次期検証（issue #17〜#22）で `web_search` 追加課金の pricing 反映、H3 言い換えクエリでの H1 パイロット（不支持）、固定プール H2 本実験（17 クエリ × 12 optimizer、9 評価クエリ・回答 324 本、`qi_geo` は `identity` 比 `pawc` -0.0304 で改善の証拠なし）、保護セクションの人手レビュー運用、H1 人手判定キットを整備した。H1 は LLM 判定で不支持（人手 2 名の判定の実施・回収は未実施）、H2 は本実験でも改善の証拠なしで、H2 の独立 2 回目・H3 本格検証・H4・L2・`web_search` 実請求額の確認は未実施。詳細は `docs/live-validation-protocol.md` §11 と `documents/qi-geo-checklist.md` §4。`documents/plan.md` は変更せず、既存の記述との矛盾はない。
- **主観指標（G-Eval）**: `benchmarks/metrics/subjective.py` に実装・テスト済みで既定は無効（`subjective.enabled: false`、U9）。issue #33 で `benchmarks/runner.py` が `subjective.enabled: true` を受け付け、`subjective.max_items` で対象 item を先頭 N 件に限定して 7 観点 × `n` 回答 × 2 条件を採点するようにした（`configs/geobench-qi-geo.yaml` は 5 件。`docs/reproduction-protocol.md` §8）。
- **README §5 の 3 指標**: Mention Rate / Factual Accuracy / Semantic Preservation は今回のスコープ外（U11、`README.md` §5 の注記）。
- **GEO-Bench の取得**: 初回は約 87.6 MB のダウンロード、またはローカル HF キャッシュが必要。データ内容（CC BY-SA 4.0）はコミットしない。
- **実 LLM の再現性**: `temperature: 0.7` のため、同一条件・キャッシュなしでは完全一致しない（E20 で確認。baseline 客観指標の相対差は約 6〜10%、optimized では約 76〜79%）。ライブ検証・次期検証では複数クエリ・複数反復の実測を追加したが、H2 本実験は 1 回のみで独立 2 回目の再現性確認は未実施。
- **実 LLM 実行の規模**: E19 / E20 は 1 クエリ・5 文書・2 オプティマイザ・回答 5 本の最小スモーク。ライブ検証（issue #1〜#7、#17〜#22）で 17 クエリ × 12 optimizer × n=3 の固定プール実験（回答 324 本）、issue #33 で GEO-Bench test 30 件 × 12 optimizer × n=3（回答 1,170 本、主観は先頭 5 件）を実施した（`docs/reproduction-protocol.md` §8）。GEO-Bench 全 1,000 件・ExtendedGEOBench・multi-query ×5 は未実行であり、費用見積りと実行計画が別途必要。
- **上流 LICENSE の著作権者行**: 未記入テンプレートのため、git 履歴と BibTeX を根拠に帰属を記載している（`docs/adr/0001-upstream-integration.md` §6）。法的な確認は別途必要。
- **上流の更新追従**: 選択的 Vendoring のため自動追従しない。上流の更新時は手動で差分確認が必要。

---

## 4. 受け入れコマンド実行結果（2026-12-21）

| コマンド | 結果 |
|---|---|
| `uv run ruff check .` | All checks passed! |
| `uv run ruff format --check .` | 108 files already formatted |
| `uv run pytest -q` | 967 passed（unit 950 + integration 17、テストファイル 41 件） |
| `uv run python tools/verify_provenance.py` | OK（exit 0） |
| `uv run python tools/check_docs_consistency.py` | OK: 15 documents checked, 0 violations（exit 0） |
| `uv run python tools/owner_check.py` | 結果 ✅ 22 / ❌ 0 / ⏭ 0（exit 0） |

DoD 15 項目の判定は E1〜E21 完了時点（2026-12-20）のまま変えない。ライブ検証（issue #6）の完了チェックと混入チェックは `documents/live-validation-checklist.md`、QI-GEO 実装フェーズ（issue #8〜#13・#15・#16）・次期検証（issue #17〜#22）・恒久対応フェーズ（issue #30〜#34）の完了確認は `documents/qi-geo-checklist.md` にある。

---

## 5. 関連ドキュメント

- `documents/plan.md` §12（Definition of Done の原文）
- `documents/schedule.md` §3 E21 / §5（DoD 対応表）
- `docs/implementation-plan.md` §11（DoD 対応表）、T6-4
- `docs/upstream-audit.md`、`docs/upstream-integration.md`、`docs/reproduction-protocol.md`
- `README.md` §11〜§14
- `documents/live-validation-checklist.md`（ライブ検証 issue #1〜#7 の完了確認）
- `documents/qi-geo-checklist.md`（QI-GEO 実装フェーズ issue #8〜#13・#15・#16、次期検証 issue #17〜#22、トラッキング #14・#23 の完了確認）
