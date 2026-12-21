# QI-GEO チェックリスト（issue #8〜#16、トラッキング #14）

| 項目 | 値 |
|---|---|
| 対象 | QI-GEO 実装フェーズ（issue #8〜#13、補完 #15・#16、トラッキング #14） |
| 確認日 | 2026-12-21 |
| 対象ページ | https://www.thch-vape.shop/guide/substance/cbx（物質辞典 CBX ページ） |
| 対象記事 | 抽出 20,181 文字、SHA-256 `0b1f3041dcd95a2ba061f54cb1f527f7aaa5591b36ce318e9766f5a4c6b5c8ae`（`updated_at` 2026-12-20、版 3.6）。H2 パイロットはプール用に先頭 6,000 文字へ切り詰め（SHA-256 `a70917c61297…`） |
| 設計・手順・結果 | `docs/live-validation-protocol.md`（第 5 版、§9 接続設計・§11 実装/検証記録） |
| 既存計画 | `documents/plan.md` §9（Phase 5 時点のスコープ。QI-GEO 実装フェーズ #8〜#16 で本体を追加）・§12、`documents/schedule.md` |
| 判定結果 | #8〜#13・#15・#16 はすべて完了。#14（トラッキング）は実装・パイロット完了、人手判定・固定プール本実験・L2 が未実施（§4） |
| リポジトリ公開設定 | public（`smapira/query-implied-geo-benchmark`） |

---

## 1. 判定方法

- 判定は **完了 / 一部 / 未実施** の 3 段階とする。
- 根拠は、実際のファイル・テスト名・実行記録（`run_id`）・受け入れコマンドの結果で示す。
- 実測値は `docs/live-validation-protocol.md` §11 の記載と照合した。
- 検証コマンド（2026-12-21、issue #13 実行）:
  - `uv run ruff check .` → All checks passed!
  - `uv run ruff format --check .` → **97 files already formatted**
  - `uv run pytest -q` → **714 passed**（`tests/unit/` 701 件 + `tests/integration/` 13 件。テストファイルは unit 34 + integration 2 = 36 ファイル）
  - `uv run python tools/verify_provenance.py` → `OK: vendored files under ... match ...`（exit 0）
- `third_party/geo_optim/LICENSE` は変更していない（SHA-256 `1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6`、バイト一致）。`LICENSE`（GPL-3.0-or-later）も変更していない。
- `experiments/<run_id>/` と `.env` は `.gitignore` 対象で、リポジトリには含まれない（本書を書いた作業ツリーにも追跡されていない）。

---

## 2. issue 別の完了状況

| issue | 内容 | 判定 | 主な成果物 | 主な根拠・数値 |
|---|---|---|---|---|
| #8 | QI-GEO 実装 01〜03: 設定・ブロック抽出・共参照解決・関係抽出 | 完了 | `src/qigeo/optimizers/qi_geo/`（`config.py`, `blocks.py`, `chunks.py`, `coref.py`, `relations.py`, `diagnostics.py`, `optimizer.py`, `_common.py`）、`tests/unit/test_qi_geo*.py` | `QiGeoConfig` 10 キーの既定値・未知キー拒否（`test_qi_geo_config.py` 31 件）、ブロック抽出・最大 800 文字分割（`test_qi_geo_blocks.py` 21 件）、共参照・関係抽出（`test_qi_geo_stages.py` 32 件）、登録・クエリ非混入（`test_qi_geo.py` 8 件） |
| #9 | QI-GEO 実装 04〜06: KG 対応付け・1 ホップ拡張・情報ギャップ検出 | 完了 | `mapping.py`, `expansion.py`, `gaps.py`, `tests/unit/test_qi_geo_graph_stages.py` | KG 対応付け（未対応はローカルノード保持）、拡張最大 `max_expansion_terms`、ギャップ検出・カバレッジ済み除外（41 件） |
| #10 | QI-GEO 実装 07〜08・ガードレール・診断・パイプライン完成 | 完了 | `ranking.py`, `edits.py`, `guardrails.py`, `diagnostics.py`, `optimizer.py`, `tests/unit/test_qi_geo_edits.py` | ランキング決定論的スコア・安定ソート、追記型局所編集（#16 で変更）、ガードレール各違反の破棄、診断 JSON（56 件）、有効編集 0 で元 `Document` 返却 |
| #11 | ランナー統合と H1 パイロット評価 | 完了 | `benchmarks/qi_geo_config.py`, `benchmarks/runner.py` / `benchmarks/live/pool_runner.py` の `qi_geo:` 対応、`benchmarks/live/qi_geo_h1.py`, `configs/live-cbx-qi-geo-h1.yaml`, protocol §11 | H1 run `20261221T002720Z-c975831f`、費用 0.245183 USD（最適化 0.162688 + 判定 0.082496）、55 回呼び出し。カバレッジ 8/17（47.1%）、見出しベースライン 17/17（100%）、妥当性 5/5。**H1 不支持**。テスト `test_qi_geo_integration.py`（7 件）・`test_live_qi_geo_h1.py`（42 件） |
| #15 | QI-GEO 不具合修正（単一行記事のブロック分割・出力トークン設計）と H1 再評価 | 完了 | `blocks.py`（最大 800 文字の文境界分割）、`coref.py`（mention 置換 JSON）、`mapping.py` / `expansion.py`（簡潔スキーマ）、`edits.py`（動的 `max_tokens`）、`qi_geo_h1.py`（見出し同数ベースライン） | H1 再実行 run `20261221T005119Z-bca518bd`、費用 0.176025 USD（最適化 0.087367 + 判定 0.088658）、75 回。カバレッジ 7/17（41.2%）、見出し 100%、見出し同数 10/17（58.8%、-17.6pt）、妥当性 5/5、編集採用 0（破棄: `claim_changed` 3、`no_change` 1、`protected_section` 1）。**H1 不支持** |
| #16 | QI-GEO 編集設計の修正: 追記型局所編集（論文 §IV.E）と段階 03 スキーマ簡潔化 | 完了 | `edits.py` / `guardrails.py`（`addition` + `grounding`、追記用の主張保持ルーブリック）、`relations.py`（`E#` 参照の配列スキーマ） | H1 再実行 run `20261221T011027Z-c7fb4a20`、費用 0.160026 USD（最適化 0.072415 + 判定 0.087611）、74 回。段階 03 は 3/3 チャンク成功（エンティティ 30・関係 41）、段階 08 は採用 1（+98 文字、アンカー `b0003`）・破棄 4（`protected_section` 3、`claim_changed` 1）、20,181 → 20,279 文字。カバレッジ 2/17（11.8%）、見出し 100%、同数 41.2%、妥当性 5/5。**H1 不支持** |
| #12 | 固定プール H2 パイロット（CBX） | 完了 | `configs/live-cbx-qi-geo.yaml`、protocol §11.7、`tests/unit/test_live_pool.py` の `qi_geo` 統合テスト | run `20261221T012404Z-81afe353`、費用 0.123608 USD（上限 1 USD、実行前見積 0.200163 USD）、5 クエリ中 2 クエリ評価・回答 6 本。`pawc` は `identity` 0.8500 / `generic_llm` 0.8333 / `qi_geo` 0.9167（mean_gain +0.0667、WTR 1.0）。`qi_geo` 編集は採用 1（+60 文字）・破棄 4（`protected_section` 3、`anchor_already_edited` 1）。**結論不能** |
| #13 | QI-GEO ドキュメント整備と完了確認 | 完了 | 本書、`README.md` §2・§4.2・§12.5・§13・§14.3、`docs/live-validation-protocol.md` 第 5 版 §11.0 サマリ・§10、`documents/schedule.md` Q6、`docs/dod-checklist.md` | 4 コマンド成功（§6）、`documents/live-validation-checklist.md` の古い記述を更新、混入チェック 0 件（§5） |
| #14 | QI-GEO 本体の実装と H1/H2 検証（トラッキング） | 一部 | 上記 #8〜#13・#15・#16 | 実装と H1（3 回）・H2（1 回）パイロットは完了。人手 2 名の H1 判定、固定プール本実験（17 クエリ × 12 optimizer）、H3/H4、L2 は未実施（§4） |

### 2.1 #8 QI-GEO 実装 01〜03

- 判定: **完了**
- 成果物: `src/qigeo/optimizers/qi_geo/config.py`（`QiGeoConfig`、§9.3 の 10 キー、未知キー拒否・型検証）、`blocks.py`（`Block`、`extract_blocks`、`MAX_BLOCK_CHARS = 800`、`chunk_text`）、`chunks.py`、`coref.py`（`resolve_coreferences`、mention 置換の決定論的適用）、`relations.py`（`extract_relations`）、`diagnostics.py`、`optimizer.py`（`QiGeoOptimizer`）、`_common.py`、`tests/unit/test_qi_geo.py`・`test_qi_geo_config.py`・`test_qi_geo_blocks.py`・`test_qi_geo_stages.py`

| 受け入れ条件（issue #8） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6（714 passed / 97 files / provenance OK） |
| 既存依存のみ（標準ライブラリ + 既存 LLMClient + PyYAML）。埋め込み・グラフ DB を追加しない | 完了 | `pyproject.toml` に追加依存なし。グラフは辞書・集合、類似度は文字 n-gram。Fake LLM テストはオフライン |
| 第三者本文・実記事本文をテストやドキュメントに使わない | 完了 | テストは合成データのみ（`test_qi_geo*.py`）。混入チェック §5 |
| `QiGeoConfig` の既定値・検証（未知キー拒否） | 完了 | `test_qi_geo_config.py` 31 件（`test_default_config_matches_protocol_table`、`test_unknown_key_error_lists_key_name` など） |
| 段階 01〜03 の出力・失敗時の記録とフォールバック | 完了 | `test_qi_geo_blocks.py` 21 件、`test_qi_geo_stages.py` 32 件（`test_parser_exception_falls_back_to_single_block`、共参照・関係抽出の不正 JSON/例外時記録） |
| 評価クエリ文字列が引数・プロンプトに混入しない | 完了 | `tests/unit/test_qi_geo.py::test_evaluation_query_is_absent_from_optimize_arguments_and_prompts`、`test_qi_geo_stages.py::test_stage_prompts_never_contain_evaluation_query` |

### 2.2 #9 QI-GEO 実装 04〜06

- 判定: **完了**
- 成果物: `mapping.py`（段階 04）、`expansion.py`（段階 05）、`gaps.py`（段階 06）、`tests/unit/test_qi_geo_graph_stages.py`

| 受け入れ条件（issue #9） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 段階 04〜06 の正常系・未対応ノード保持・語彙ファイル指定/null・失敗時の安全側続行 | 完了 | `test_qi_geo_graph_stages.py` 41 件（`test_stage04_maps_entities_and_keeps_unmatched_as_local_nodes`、`test_stage05_expands_one_hop_with_rationale_and_builds_coverage_map`、`test_stage06_returns_anchored_gaps_and_serializes`、`test_stage06_excludes_concepts_already_in_coverage_map` など） |
| 既存依存のみ・合成データのみ | 完了 | 追加依存なし、テストは Fake LLM と合成データ |
| 評価クエリを一切参照しない | 完了 | `test_qi_geo_graph_stages.py::test_stage_prompts_never_contain_evaluation_query`、`test_full_optimizer_runs_stages_01_to_08_and_keeps_original_document` |

### 2.3 #10 QI-GEO 実装 07〜08・ガードレール・診断

- 判定: **完了**
- 成果物: `ranking.py`（段階 07）、`edits.py`（段階 08。初期は置換編集、#16 で追記型へ変更）、`guardrails.py`（数値・引用・局所性・保護セクション・主張保持）、`diagnostics.py`（`experiments/<run_id>/qi_geo/<sanitized source_id>.json`）、`optimizer.py`（段階 01〜08 統合、有効編集 0 で元 `Document`）、`tests/unit/test_qi_geo_edits.py`

| 受け入れ条件（issue #10） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 段階 07 の決定論的スコア・安定ソート・上位 K | 完了 | `test_qi_geo_edits.py::test_stage07_scores_with_convergence_and_relation_importance_and_caps_top_k`、`test_stage07_ties_sort_stably_by_anchor_position` |
| 段階 08 の局所性（他ブロックはバイト一致）・異常出力の破棄 | 完了 | `test_qi_geo_edits.py::test_stage08_applies_local_edit_and_keeps_other_blocks_byte_identical`、`test_stage08_discards_bad_outputs_and_keeps_original`、`test_stage08_multi_block_response_is_discarded_as_locality_violation` |
| ガードレール各違反で破棄 | 完了 | `test_guardrail_preserve_numbers_rejects_added_numeric_tokens`、`test_guardrail_preserve_citations_rejects_added_citations`、`test_guardrail_protected_section_body_keyword_marks_review_and_discards`、`test_guardrail_claim_change_rejects_edit_and_keeps_original` |
| 有効編集 0 で元文書返却・例外伝播 | 完了 | `test_stage08_zero_valid_edits_returns_empty_result`、`test_optimizer_with_no_valid_edits_returns_original_and_records_discard`、`test_optimizer_propagates_unrecoverable_exception` |
| 診断は `experiments/` 配下のみ・`diagnostics_dir=None` で書かない | 完了 | `test_optimizer_writes_diagnostics_with_all_keys_and_usage`、`test_optimizer_without_diagnostics_dir_writes_nothing`、`test_diagnostics_path_sanitizes_dangerous_source_id` |
| 既存依存のみ・ネットワーク不要・合成データのみ | 完了 | 追加依存なし、Fake LLM、§5 |

### 2.4 #11 ランナー統合と H1 パイロット評価

- 判定: **完了**
- 成果物: `benchmarks/qi_geo_config.py`（`qi_geo:` 10 キー + `diagnostics` の検証）、`benchmarks/runner.py` / `benchmarks/live/pool_runner.py`（`qi_geo:` 受け付け、UNKNOWN キー拒否、`diagnostics_dir = experiments/<run_id>/`、`CachedLLMClient`）、`benchmarks/live/qi_geo_h1.py`、`configs/live-cbx-qi-geo-h1.yaml`、`tests/unit/test_qi_geo_integration.py`・`tests/unit/test_live_qi_geo_h1.py`、protocol §11

| 受け入れ条件（issue #11） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| ランナー統合（`qi_geo:` 設定・未知キー拒否・診断出力先・既存挙動不変） | 完了 | `test_qi_geo_integration.py` 7 件（`test_runner_with_qi_geo_writes_diagnostics_under_run_dir`、`test_runner_config_rejects_unknown_qi_geo_key`、`test_pool_runner_with_qi_geo_writes_diagnostics_and_keeps_queries_out`、`test_runner_cli_dry_run_validates_qi_geo_config`）、`tests/unit/test_live_pool.py` の `test_committed_qi_geo_config_loads_without_target_keys` など |
| 実 LLM で H1 を実行し、結果を報告 | 完了 | run `20261221T002720Z-c975831f`、費用 0.245183 USD。17 本の実クエリは評価にのみ使用。カバレッジ 8/17（47.1%）、見出し全件 17/17（100.0%）、妥当性 5/5（100.0%）。**H1 不支持**（§11.3）。単一 20,181 文字ブロックと JSON 切り詰め（段階 02 は 3/3、04/05 は `invalid_json`、03 は 1/3、08 は 5/5 が `invalid_json`）を記録し #15 へ |
| 評価クエリが最適化に渡っていないことをテスト・プロンプトで担保 | 完了 | `test_qi_geo.py::test_evaluation_query_is_absent_from_optimize_arguments_and_prompts`、`test_qi_geo_edits.py::test_full_pipeline_prompts_and_arguments_exclude_evaluation_query`、`test_live_qi_geo_h1.py::test_run_h1_never_passes_evaluation_queries_to_optimizer`、`test_qi_geo_integration.py::test_pool_runner_with_qi_geo_writes_diagnostics_and_keeps_queries_out` |
| 本文・診断・GSC 生値・API キーをコミットしない | 完了 | `experiments/` は `.gitignore`、§5 の混入チェック 0 件 |

### 2.5 #15 QI-GEO 不具合修正と H1 再評価

- 判定: **完了**
- 成果物: `blocks.py`（文境界で最大 `MAX_BLOCK_CHARS = 800` 分割）、`coref.py`（mention 置換 JSON、最大 8 組）、`mapping.py` / `expansion.py`（簡潔スキーマ）、`edits.py`（`edit_max_tokens`）、`qi_geo_h1.py`（`headings_same_count` 条件）、protocol §11（§11.1.1・§11.3〜11.5）

| 受け入れ条件（issue #15） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 段階 01 の長文ブロック分割（文境界・最大長・再構成不変条件） | 完了 | `test_qi_geo_blocks.py::test_long_single_line_paragraph_splits_at_sentence_boundaries`、`test_overlong_sentence_is_hard_split_at_max_block_chars`、`test_structural_blocks_longer_than_limit_are_not_split` |
| 段階 02 の出力設計（mention 置換）と 8,000 文字での上限内見積もり | 完了 | `test_qi_geo_stages.py::test_coreference_mentions_only_response_is_applied_deterministically`、`test_coreference_output_token_bound_fits_1024_for_8000_char_japanese_text` |
| 段階 04/05/08 の出力上限・動的 `max_tokens` | 完了 | `test_qi_geo_graph_stages.py::test_stage04_accepts_indexed_tuple_schema_and_fits_output_limit`、`test_stage05_accepts_compact_term_arrays_and_fits_output_limit`、`test_qi_geo_edits.py::test_edit_max_tokens_scales_with_block_length_and_floor_at_base_cap` |
| H1 の同数ベースライン比較（事前登録の判定は不変） | 完了 | `test_live_qi_geo_h1.py::test_heading_candidates_same_count_returns_document_order_prefix`、`test_build_summary_same_count_baseline_is_reported_separately`。判定基準・閾値は変更なし |
| H1 再実行の実測報告（run_id・費用・段階別・カバレッジ・妥当性・判定） | 完了 | run `20261221T005119Z-bca518bd`、費用 0.176025 USD。段階 01 は 28 ブロック（段落、234〜800 文字）、02 は 3/3 成功（mention 24）、03 は 1/3 成功、04 はノード 18/18・関係 18/18、05 は拡張 13 件、06 は候補 14 件、07 は上位 5 件、08 は 5/5 JSON 解釈・採用 0（`claim_changed` 3、`no_change` 1、`protected_section` 1）、`review_required` 2。カバレッジ 7/17（41.2%）、見出し 100%、同数 10/17（58.8%）、妥当性 5/5。**H1 不支持** |
| 本文・診断・GSC 生値・API キーをコミットしない／`LICENSE` の CRLF を壊さない | 完了 | §5、§6 |

### 2.6 #16 追記型局所編集と段階 03 スキーマ簡潔化

- 判定: **完了**
- 成果物: `edits.py` / `guardrails.py`（論文 §IV.E に合わせた追記型編集 `anchor_id` / `addition` / `grounding`、`missing_grounding`・`no_change`・`claim_changed`・`protected_section`、追記用ルーブリック）、`relations.py`（`E#` 参照の配列スキーマ）、protocol §11（§11.1.2・§11.3〜11.5）

| 受け入れ条件（issue #16） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 段階 08 の追記型編集（原文保持・他ブロックのバイト一致） | 完了 | `test_qi_geo_edits.py::test_stage08_appends_addition_and_keeps_other_blocks_byte_identical`、`test_append_addition_separator_rules_preserve_original_prefix` |
| `grounding` 必須・空追記破棄・追記への数値/引用ガードレール・主張保持（追記許容・矛盾拒否）・保護セクション維持 | 完了 | `test_stage08_addition_requires_grounding_and_nonempty_text`、`test_stage08_addition_enforces_number_and_citation_guardrails`、`test_stage08_addition_claim_check_allows_addition_and_rejects_contradiction`、`test_guardrail_protected_section_addition_marks_review_and_discards` |
| 旧置換形式の後方互換 | 完了 | `test_stage08_applies_local_edit_and_keeps_other_blocks_byte_identical` ほか既存テスト |
| 段階 03 新スキーマの正常系・異常系・8,000 文字チャンクの上限内見積もり | 完了 | `test_qi_geo_stages.py::test_relation_extraction_compact_schema_resolves_ids_and_skips_bad_refs`、`test_relation_output_token_bound_fits_1024_for_8000_char_japanese_text`（最悪 1,152 文字・811 トークン ≤ 1024） |
| H1 再実行の実測報告（採用件数・理由・カバレッジ・判定） | 完了 | run `20261221T011027Z-c7fb4a20`、費用 0.160026 USD。段階 03 は 3/3 成功（エンティティ 30・関係 41）、段階 08 は 5/5 解釈・採用 1（アンカー `b0003`、追記 98 文字、`grounding` 2 件）・破棄 4（`protected_section` 3、`claim_changed` 1）、`review_required` 3 試行。最適化文書 20,181 → 20,279 文字（他 27 ブロックはバイト一致）。カバレッジ 2/17（11.8%）、見出し 100%、同数 7/17（41.2%）、妥当性 5/5。**H1 不支持** |
| 本文・診断・GSC 生値・API キーをコミットしない／ガードレールを緩めない | 完了 | §5、§4（保護セクションは自動採用しない） |

### 2.7 #12 固定プール H2 パイロット

- 判定: **完了**
- 成果物: `configs/live-cbx-qi-geo.yaml`（5 クエリ・`identity` / `generic_llm` / `qi_geo`・`n: 3`・`max_chars: 6000`・`max_competitors: 4`・`qi_geo:` 設定）、`tests/unit/test_live_pool.py`（`test_committed_qi_geo_config_loads_without_target_keys`、`test_pool_runner_passes_qi_geo_config_and_experiments_run_dir`、`test_pool_runner_qi_geo_diagnostics_false_writes_nothing`、`test_cli_dry_run_reports_committed_qi_geo_config` など）、protocol §11.7

| 受け入れ条件（issue #12） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 設定 `configs/live-cbx-qi-geo.yaml` の検証・`--dry-run`・未知キー拒否 | 完了 | `tests/unit/test_live_pool.py::test_committed_qi_geo_config_loads_without_target_keys`、`test_pool_runner_passes_qi_geo_config_and_experiments_run_dir`、`test_pool_runner_qi_geo_diagnostics_false_writes_nothing`、`test_cli_dry_run_reports_committed_qi_geo_config`、`tests/unit/test_qi_geo_integration.py::test_runner_config_rejects_unknown_qi_geo_key` |
| パイロット実行と実測報告（run_id・費用・optimizer 別指標・クエリ別表・スキップ理由） | 完了 | run `20261221T012404Z-81afe353`、費用 0.123608 USD（上限 1 USD）、usage 99,422 / 10,898 / 110,320。5 クエリ中 2 クエリ評価（`cbx リキッド 違法`・`cbx 指定薬物`）・3 クエリ `no_external_citations`、回答 6 本。`pawc` 平均: `identity` 0.8500 / `generic_llm` 0.8333 / `qi_geo` 0.9167。`identity` 比 `qi_geo`: mean_gain +0.0667、WTR 1.0000、WCP +0.0667、DR 0.0000。`citation_rate` は全条件 1.0000。**結論不能**（§11.7.5） |
| `qi_geo` の編集採用・破棄理由の記録 | 完了 | 採用 1（アンカー `b0004`、追記 60 文字、`grounding` 2 件、6,000 → 6,060 文字）、破棄 4（`protected_section` 3、`anchor_already_edited` 1）、`review_required` 2 試行。診断は `experiments/20261221T012404Z-81afe353/qi_geo/` のみに保存 |
| 本文・第三者本文・診断をコミットしない | 完了 | `experiments/` は `.gitignore`、§5 |

### 2.8 #13 QI-GEO ドキュメント整備と完了確認

- 判定: **完了**
- 成果物: 本書、`README.md`（§2 検証仮説の現状、§4.2 Treatment、§12.5 QI-GEO の実行方法と結果、§13 構成・主要ドキュメント、§14.3・§14.4）、`docs/live-validation-protocol.md`（第 5 版、§9.1・§9.3・§9.5.3・§10・§11.0 全体サマリ）、`documents/schedule.md`（Q6 完了・最終検証）、`docs/dod-checklist.md`（テスト件数・QI-GEO 実装状況の更新、DoD 判定は不変）、`documents/live-validation-checklist.md`（古い QI-GEO 未実装記述の更新）

| 受け入れ条件（issue #13） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| #8〜#13（＋#15・#16）が根拠付きで完了として記録され、未実施事項が明記されている | 完了 | §2（各 issue の受け入れ条件と根拠）、§3（費用）、§4（未実施・制約）、§2.9（#14 更新用サマリ） |
| 追跡ファイルへの秘密情報・外部データ混入が 0 件 | 完了 | §5（11 項目のチェック、混入 0 件） |

### 2.9 #14（トラッキング）更新用の完了サマリ

- 判定: **一部**（実装 Q1〜Q6 と H1/H2 パイロットは完了。全体ゴールの残りは §4）
- タスクチェックリスト更新用の 1 行サマリ:

| issue | 結果（1 行） |
|---|---|
| #8 | `src/qigeo/optimizers/qi_geo/` に段階 01〜03（`QiGeoConfig`・ブロック抽出・共参照解決・関係抽出）を実装し、Fake LLM 単体テスト・クエリ非混入を確認 |
| #9 | 段階 04〜06（KG 対応付け・1 ホップ拡張・情報ギャップ検出）を実装し、語彙未指定/null・失敗時の安全側続行をテストで固定 |
| #10 | 段階 07〜08・ガードレール・診断・パイプラインを完成し、編集破棄・元文書返却・診断出力先をテストで固定 |
| #11 | `qi_geo:` のランナー統合と H1 パイロットを実施（run `20261221T002720Z-c975831f`、0.245183 USD、カバレッジ 47.1%、H1 不支持） |
| #15 | 単一行記事の文境界分割（最大 800 文字）と出力トークン設計を修正し H1 再評価（run `20261221T005119Z-bca518bd`、0.176025 USD、カバレッジ 41.2%、H1 不支持） |
| #16 | 追記型局所編集と段階 03 の簡潔スキーマを実装し H1 再評価（run `20261221T011027Z-c7fb4a20`、0.160026 USD、編集採用 1・+98 文字、カバレッジ 11.8%、H1 不支持） |
| #12 | 固定プール H2 パイロットを実行（run `20261221T012404Z-81afe353`、0.123608 USD、2 クエリ評価・回答 6 本、`pawc` `qi_geo` 0.9167 / `identity` 0.8500、結論不能） |
| #13 | README・protocol §11.0・schedule・DoD チェック・本書を整備し、最終検証 714 passed / 97 files / provenance OK・混入 0 件を確認 |

---

## 3. 費用の合計（実 API、トークン単価のみ）

QI-GEO フェーズの実 API 実行（すべて 2026-12-21、`web_search` 追加課金は未算入）:

| issue | 内容 | `run_id` | 費用 (USD) |
|---|---|---|---:|
| #11 | H1 パイロット初回 | `20261221T002720Z-c975831f` | 0.245183 |
| #15 | H1 再評価 | `20261221T005119Z-bca518bd` | 0.176025 |
| #16 | H1 再評価（追記型編集） | `20261221T011027Z-c7fb4a20` | 0.160026 |
| #12 | H2 固定プール・パイロット | `20261221T012404Z-81afe353` | 0.123608 |
| | **QI-GEO フェーズ小計** | | **0.704842** |

ライブ検証フェーズ（`documents/live-validation-checklist.md` §3）: 0.116060 + 0.020340 + 0.048860 + 0.169957 = **0.355217 USD**。

**合計: 0.704842 + 0.355217 = 1.060059 USD（約 1.06 USD）**。

検算: `0.245183 + 0.176025 = 0.421208`、`+ 0.160026 = 0.581234`、`+ 0.123608 = 0.704842`。`0.704842 + 0.355217 = 1.060059`。

- いずれも当時の `configs/pricing.yaml` のトークン単価のみによる概算であり、`web_search` ツール呼び出し自体の追加課金とページ取得の通信費は含まない（当時の記録で書き換えない）。#17 で追加課金（$10 / 1k calls、確認日 2026-12-21 UTC）を pricing に反映し、web_search 課金込みの換算は protocol §6.7 に追記した（QI-GEO フェーズ下限 5 回で約 0.754842 USD）。実請求額は未確認。
- QI-GEO フェーズの各実行の事前見積は #11 0.857781 USD、#15・#16 0.940783 USD（#16 は 0.9407835）、#12 0.200163 USD で、いずれも上限 1.0 USD 以内だった。
- ライブ検証フェーズの 0.355217 USD には #3 の補足確認（約 0.0046 USD、protocol §6.6）を含まない。これを含めると合計は約 1.0647 USD。
- 生データ・診断・最適化文書は `experiments/<run_id>/` にのみあり、リポジトリには集計・手順・短い引用のみを残す。

---

## 4. 未実施・制約

- **人手 2 名による H1 の独立判定は未実施**。LLM 判定は 3 回とも **H1 不支持**だが暫定であり、クエリの出所・H1 の仮説を見せない独立判定と不一致時の裁定・一致度（Cohen's κ など）が残る（protocol §9.5.1・§11.5）。
- **H1 判定は非決定的**。同じ記事・同じクエリセット・同じ判定モデル・変更しない事前登録基準でも、上位 5 ギャップの選定と LLM 判定の変動によりカバレッジは 47.1%（#11）→ 41.2%（#15）→ 11.8%（#16）と変動した。1 回の実行で能力を断定せず、複数反復と held-out クエリ（言い換え・別意図）が必要（protocol §11.5）。
- **保護セクションへの編集は自動採用しない**。H1 #16 の編集 5 試行のうち 3 試行（H2 でも 5 試行中 3 試行）が `protected_section` で破棄され `review_required` が立った。ガードレールは事前登録のまま緩めておらず、CBX 記事で採用を増やすには人手レビュー工程またはギャップ／アンカー選定の改善が必要。
- **H3（言い換え耐性）は未実施**。`configs/live-cbx-paraphrases.yaml` は作っていない（protocol §9.4・§9.5.2）。
- **H4 の本格検証は未実施**。日本語の実ページ・実クエリでのパイロット（本フェーズ）は行ったが、原論文の数値との直接比較はデータセット・指標・モデルの違いから行わない（protocol §9.5.2）。
- **固定プール本実験は未実施**。17 クエリ × 12 optimizer（`identity` + 9 手法 + `generic_llm` + `qi_geo`）× n=3（protocol §9.5.3 段階 3、概算 2.6 USD、上限 5 USD の提案）。#12 は 5 クエリ中 2 クエリ評価・回答 6 本で結論不能、#4 も 2 クエリのみ。プールは実行ごとにライブ `web_search` の引用から作り直されるため、#4 と #12 の評価クエリの重なりは `cbx リキッド 違法` の 1 本のみ。
- **L2（公開後の前後比較）は未実施**。対象記事の改稿は別リポジトリ・サイト側のコンテンツゲートを通す必要があり、費用の承認も必要（28 日で約 9.18 USD・上限 15 USD、44 日延長で約 19.23 USD・上限 25 USD は提案値。protocol §8）。
- **`web_search` 追加課金は当時の記録では未算入**。#17 で `configs/pricing.yaml` に `web_search_per_1000_calls_usd: 10.00`（確認日 2026-12-21 UTC、`gpt-5.4-mini` 固有料金は公式表に無いため GA `web_search` の既定料金を前提）を追加し、ランナーは呼び出し回数と費用を記録する。過去の実行は記録を書き換えず、換算表（protocol §6.7）で補足した。実請求額は未確認。
- **H2 は先頭 6,000 文字のみ**。固定プール条件（protocol §7）に合わせて対象記事を先頭 6,000 文字に切り詰めた（`truncated: true`、保持後 SHA-256 `a70917c61297…`）。記事後半 6,000 文字以降は H1（全文 20,181 文字）でのみ扱った。
- **記事本文の修正は本リポジトリから行わない**。本番記事は公開済みで、編集はサイト側の別リポジトリとコンテンツゲートを通す（protocol §5.1）。
- **主張保持チェックは LLM 判定**。`require_claim_check` はルーブリック付き LLM 判定で、人手スポットチェックは未実施。数値・引用・URL・出典ラベルの創作禁止と局所性は決定論的検証。
- **診断・最適化文書・回答本文・第三者本文・GSC 生値・API キーはコミットしない**。`experiments/` と `.env` は `.gitignore` 対象（§5）。

---

## 5. 秘密情報・外部データの混入チェック（2026-12-21 実行）

対象は追跡ファイル 149 ファイルと新規の本書（計 150 ファイル）。リポジトリは public であるため、追跡ファイルは公開前提で確認した。本書は検索パターンと検索例を引用しているため、一部の件数には本書自身の記載が含まれる（注記を参照）。

| # | 対象 | 検索コマンド | 該当件数 | 判定 |
|---|---|---|---|---|
| 1 | 追跡ファイルに `.env` / `experiments/` / `.cassettes/` / `__pycache__` / `.pyc` が含まれない | `{ git ls-files; echo documents/qi-geo-checklist.md; } \| grep -nE '(^\|/)\.env\|^experiments/\|\.cassettes\|__pycache__\|\.pyc$'` | 0 | 混入なし（`.gitignore` に `experiments/`、`.cassettes/`、`.env`、`__pycache__/` あり） |
| 2 | API キー様文字列（`sk-` / `sk-proj-`） | `{ git ls-files -z; printf 'documents/qi-geo-checklist.md\0'; } \| xargs -0 grep -lE 'sk-(proj-)?[A-Za-z0-9_-]{8,}'` | 0 ファイル | 混入なし |
| 3 | `Bearer` + 長文字列 | `{ git ls-files -z; printf 'documents/qi-geo-checklist.md\0'; } \| xargs -0 grep -lE 'Bearer [A-Za-z0-9._-]{16,}'` | 0 ファイル | 混入なし |
| 4 | `OPENAI_API_KEY=` への実値代入 | `{ git ls-files -z; printf 'documents/qi-geo-checklist.md\0'; } \| xargs -0 grep -lEi 'OPENAI_API_KEY[=:][[:space:]]*["\x27]?[A-Za-z0-9_-]{8,}'` | 0 ファイル | 混入なし。README の例は `export OPENAI_API_KEY="..."` のみ |
| 5 | GSC 生値（`impressions` / `clicks` / `ctr` / `position` と数値の組） | `{ git ls-files -z; printf 'documents/qi-geo-checklist.md\0'; } \| xargs -0 grep -nEi '(impressions\|clicks\|ctr\|position)[^a-zA-Z]{0,4}[:=]?[[:space:]]*[0-9]'` | 9 行（7 ファイル。うち 1 行は本書） | 混入なし（画面の内訳を下に記載） |
| 6 | GSC 取得 JSON の断片 | `{ git ls-files -z; printf 'documents/qi-geo-checklist.md\0'; } \| xargs -0 grep -lE '"(rows\|startDate\|endDate\|dimensionFilterGroups)"'` | 0 ファイル | 混入なし（取得条件は protocol §2.2 と `benchmarks/live/queries.py` の説明文のみ） |
| 7 | クエリセットへの数値混入 | `configs/live-cbx-queries.yaml` の目視と `tests/unit/test_live_queries.py::test_load_queries_rejects_unknown_entry_key` | キーは `query` / `source` / `note` のみ | 許容。クエリ文字列（例 `cbx 大麻`）は設計上コミットする。表示回数・クリック数・順位は入れていない |
| 8 | 第三者の本文 | 追跡ファイルの拡張子確認と競合ドメイン名の検索 | 5 ファイル（非コード: `.gitattributes` / `.gitignore` / `.python-version` / `LICENSE` / `third_party/geo_optim/LICENSE`） | 混入なし。HTML・取得 JSON は 0 ファイル |
| 9 | 対象記事の本文 | `{ git ls-files -z; printf 'documents/qi-geo-checklist.md\0'; } \| xargs -0 grep -nE 'おすすめ商品\|CBXランキング\|ページ Version'` | 11 行（5 ファイル。うち 2 行は本書） | 混入なし（内訳を下に記載） |
| 10 | 開発用 URL・内部ホスト名 | `{ git ls-files -z; printf 'documents/qi-geo-checklist.md\0'; } \| xargs -0 grep -lEi 'localhost\|127\.0\.0\.1\|(stg\|dev\|internal\|staging)\.(thch\|routeflags)'` | 2 ファイル（本書と `documents/live-validation-checklist.md` の記載） | 混入なし（ヒットは検索パターンの記載のみ） |
| 11 | リポジトリ公開設定と記述の整合 | `gh repo view smapira/query-implied-geo-benchmark --json visibility -q .visibility` | `PUBLIC` | 確認済み。README §10 の公開前提の記述と一致 |

5 行目の内訳（GSC の実値ではない）: `benchmarks/live/runner.py` の `first_citation_position` の説明、`documents/live-validation-checklist.md` の本表自身の記載、`src/qigeo/optimizers/qi_geo/ranking.py` の `rank=position + 1`、`tests/unit/test_live_queries.py` の合成フィクスチャ `entry["impressions"] = 467`、`tests/unit/test_live_runner.py` の `first_citation_position` のアサート（3 行）、`third_party/geo_optim/prompts/geval/subjpos_detailed.txt` の上流プロンプト "Subjective Position (1-5)"、`documents/qi-geo-checklist.md` の本記載行。

9 行目の内訳: `benchmarks/live/article.py` の抽出除外規則コメント（おすすめ商品 / CBXランキング）、`docs/live-validation-protocol.md` §2.1・§5 のウィジェット名と版表示（ページ Version：3.6）、`documents/live-validation-checklist.md` §2.1 の版表示と本表自身の記載、`tests/unit/test_live_article.py` の合成 HTML フィクスチャ 4 行、`documents/qi-geo-checklist.md` の本行と本記載行（2 行）。記事本文は含まない。

注記: 件数は追跡 149 ファイルと新規の本書（計 150 ファイル）に対して 2026-12-21 に実行した。本書は検索パターンと検索例を本文に引用しているため、10 行目の `localhost` のヒットは本書と既存チェックリスト自身の記載である。5・9 行目も本書自身の記載（検索パターンと内訳の引用）を含む（内訳は上記）。いずれも GSC の実値・秘密情報・第三者の本文・実記事本文ではない。

---

## 6. 受け入れコマンド実行結果（2026-12-21、issue #13）

| コマンド | 結果 |
|---|---|
| `uv run ruff check .` | All checks passed! |
| `uv run ruff format --check .` | 97 files already formatted |
| `uv run pytest -q` | 714 passed（unit 701 + integration 13、テストファイル 36 件） |
| `uv run python tools/verify_provenance.py` | OK（exit 0） |

`third_party/geo_optim/LICENSE` は HEAD とバイト一致（SHA-256 `1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6`、CRLF を保持。`.gitattributes` の `third_party/geo_optim/** -text`）。`LICENSE`（GPL-3.0-or-later）は変更していない。

---

## 7. 関連ドキュメント

- `docs/live-validation-protocol.md`（第 5 版、§9 QI-GEO 接続設計、§11.0 全体サマリ、§11.1〜11.7 実装・H1/H2 記録）
- `documents/live-validation-checklist.md`（ライブ検証 issue #1〜#7 の完了状況・実測値・混入チェック）
- `documents/plan.md` §9（QI-GEO の位置づけ・評価用クエリの非混入）、§12（Definition of Done）
- `documents/schedule.md` §2.1（QI-GEO 実装フェーズ Q1〜Q6）
- `docs/dod-checklist.md`（DoD 15 項目の達成状況。判定は不変で、テスト件数と QI-GEO 実装状況を 2026-12-21 に更新）
- `README.md` §2（検証仮説）、§4.2（Treatment）、§12.5（ライブ検証）、§13（構成・主要ドキュメント）、§14.3（差異・制約）
