# QI-GEO チェックリスト（issue #8〜#22・#30〜#35、トラッキング #14・#23・#35）

| 項目 | 値 |
|---|---|
| 対象 | QI-GEO 実装フェーズ（issue #8〜#13、補完 #15・#16、トラッキング #14）、次期検証（issue #17〜#22、トラッキング #23）、恒久対応フェーズ S1〜S5（issue #30〜#34、トラッキング #35） |
| 確認日 | 2026-12-21（issue #22 で最終確認、issue #33・#34 追記） |
| 対象ページ | https://www.thch-vape.shop/guide/substance/cbx（物質辞典 CBX ページ） |
| 対象記事 | 抽出 20,181 文字、SHA-256 `0b1f3041dcd95a2ba061f54cb1f527f7aaa5591b36ce318e9766f5a4c6b5c8ae`（`updated_at` 2026-12-20、版 3.6）。H2 パイロットはプール用に先頭 6,000 文字へ切り詰め（SHA-256 `a70917c61297…`） |
| 設計・手順・結果 | `docs/live-validation-protocol.md`（第 7 版、§9 接続設計・§11 実装/検証記録 §11.0〜§11.11・§12 GEO-Bench QI-GEO 再現）、`docs/reproduction-protocol.md` §8 |
| 既存計画 | `documents/plan.md` §9（Phase 5 時点のスコープ。QI-GEO 実装フェーズ #8〜#16 で本体を追加）・§12、`documents/schedule.md` |
| 判定結果 | #8〜#13・#15〜#22・#30〜#34 はすべて完了。#14（トラッキング）は実装・H1/H2 パイロット・H3 パイロット・保護セクションのレビュー運用・人手判定キットまで完了し、残りは §4。#23（次期検証トラッキング）は R1〜R6（#17〜#22）が完了し、残りは §4。#33（S4）は GEO-Bench 再現実験を完走（部分的一致・結論不能）。#35（恒久対応トラッキング）は S1〜S5（#30〜#34）の完了でクローズ。残る未実施は §4（人手待ちの #24〜#29） |
| リポジトリ公開設定 | public（`smapira/query-implied-geo-benchmark`） |

---

## 1. 判定方法

- 判定は **完了 / 一部 / 未実施** の 3 段階とする。
- 根拠は、実際のファイル・テスト名・実行記録（`run_id`）・受け入れコマンドの結果で示す。
- 実測値は `docs/live-validation-protocol.md` §11（QI-GEO 実装・H1/H2/H3）と §12（GEO-Bench 再現）の記載と照合した。
- 検証コマンド（2026-12-21、issue #34 追記。`page_report.py` の追加後に 969 passed（抽出・引用率の修正で +4）。`--online` 追加後は 919 passed、issue #34 時点は 910 passed、issue #33 時点は 908 passed / 105 files、issue #22 時点は 817 passed / 101 files、issue #13 時点は 714 passed / 97 files）:
  - `uv run ruff check .` → All checks passed!
  - `uv run ruff format --check .` → **108 files already formatted**
  - `uv run pytest -q` → **969 passed**（`tests/unit/` 952 件 + `tests/integration/` 17 件。テストファイルは unit 39 + integration 2 = 41 ファイル）
  - `uv run python tools/verify_provenance.py` → `OK: vendored files under ... match ...`（exit 0）
  - `uv run python tools/check_docs_consistency.py` → `OK: 15 documents checked, 0 violations`（exit 0）
  - `uv run python tools/owner_check.py` → `結果: ✅ 22 / ❌ 0 / ⏭ 0`（exit 0）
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
| #14 | QI-GEO 本体の実装と H1/H2 検証（トラッキング） | 一部 | 上記 #8〜#13・#15・#16 と次期検証 #17〜#21 | 実装、H1（主クエリ 3 回・言い換え 1 回）、H2 パイロット、H2 固定プール本実験（17 クエリ × 12 optimizer）、保護セクションのレビュー運用、人手判定キットは完了。残りは §4（人手 2 名の H1 判定の実施・回収、H2 の独立 2 回目、H3 の本格検証、H4、L2） |
| #17 | `web_search` 追加課金の確認と pricing 反映 | 完了 | `configs/pricing.yaml`、`benchmarks/metrics/cost.py`、`src/qigeo/llm/web_search.py`、ランナーの manifest / results、protocol §6.7 | `web_search_per_1000_calls_usd: 10.00`（確認日 2026-12-21 UTC、`gpt-5.4-mini` 固有料率は未公表のため前提値）、`web_search_calls` / `web_search_calls_source` / `web_search_cost_usd`、過去分換算（旧 run 約 +0.42 USD） |
| #18 | H3 言い換えクエリセットと H1 カバレッジ評価 | 完了 | `configs/live-cbx-paraphrases.yaml`（17 本）、`benchmarks/live/qi_geo_h1.py --queries`、protocol §11.8 | run `20261221T033326Z-294e2c99`、費用 0.158048 USD、QI-GEO 2/17（11.8%）、見出し全件 17/17、同数 12/17（70.6%）、妥当性 5/5、**H1 不支持** |
| #19 | 固定プール H2 本実験（17 クエリ × 12 optimizer × n=3） | 完了 | `configs/live-cbx-full-pool.yaml`、`benchmarks/live/article.py`（HTML 木の反復走査）、protocol §11.9 | run `20261221T034350Z-b5f374d3`、費用 1.307671 USD（`web_search` 0.223653 を含む）、9 評価クエリ・回答 324 本、`pawc` identity 0.8304 / qi_geo 0.8000（mean_gain -0.0304、95% CI [-0.0776, +0.0197]）、**H2 は支持されない（改善の証拠なし）** |
| #20 | 保護セクション編集の人手レビュー運用 | 完了 | `benchmarks/live/qi_geo_review.py`、`tests/unit/test_live_qi_geo_review.py`、protocol §11.10 | `export` / `apply`、approve のみ適用、ガードレール再検査、`experiments/` 外は `--force`。`append_addition` がブロック末尾の空行の前に追記するよう修正 |
| #21 | 人手 H1 判定キット | 完了 | `benchmarks/live/qi_geo_h1_human.py`、`tests/unit/test_live_qi_geo_h1_human.py`、protocol §11.11 | `export` で盲検 CSV と候補一覧、`score` でカバレッジ・一致率・Cohen's κ 等を JSON + MD。`experiments/` 外は `--force`。人手判定の実施・回収は未実施 |
| #22 | 次期検証のドキュメント整備と完了確認 | 完了 | `README.md`、`docs/live-validation-protocol.md` 第 6 版、本書、`documents/schedule.md`、`documents/live-validation-checklist.md`、`docs/dod-checklist.md` | 4 コマンド成功（§6）、混入チェック 0 件（§5）、未実施事項を §4 に明記。`documents/plan.md` は変更せず矛盾なし |
| #23 | 次期検証のトラッキング（R1〜R6） | 完了 | 上記 #17〜#22、`documents/schedule.md` §2.2 | R1〜R6 すべて完了（2026-12-21）。全体ゴールの残りは §4（人手判定の実施・回収、H2 の独立 2 回目、H3 本格検証・H4、L2、`web_search` 実請求額の確認） |
| #30 | ドキュメント整合チェックの恒久化（S1） | 完了 | `tools/check_docs_consistency.py`、`tests/unit/test_docs_consistency.py`（21 件）、既存ドキュメントの不整合修正 | 相対リンク・バッククォートのリポジトリパス・`docs/live-validation-protocol.md` の節参照・`AGENTS.md` §3.4/§3.5 と `documents/schedule.md` §2.2/§2.3 の issue 一覧を検査。標準ライブラリのみ・ネットワーク不要。単体テスト 21 件。詳細は §2.18 |
| #31 | オーナー向けワンストップ検証（S2） | 完了 | `tools/owner_check.py`、`docs/owner-runbook.md`、`tests/unit/test_owner_check.py`（22 件） | 費用 0・API キー不要で 4 グループ 22 項目（環境 7・設定 11・`experiments/` 1・演習 3）。`--skip-tests` / `--json` あり。実行結果 ✅ 22 / ❌ 0 / ⏭ 0。詳細は §2.19 |
| #32 | 承認済み編集を H2/H1 計測に反映（S3） | 完了 | `apply_approved_edits` / `build_review_record`（`benchmarks/live/qi_geo_review.py`）、`benchmarks/live/pool_runner.py` と `benchmarks/live/qi_geo_h1.py` の `review_file`、protocol §11.10.9 | 承認済みの保護セクション追記を最適化後の文書に適用してから計測し、manifest / results の `review` と診断の `review_applied` に記録。構造不一致はエラーで停止、ガードレール再検査で拒否した項目はスキップして記録。27 テスト追加。詳細は §2.20 |
| #33 | GEO-Bench 上での QI-GEO 再現実験（S4） | 完了 | `configs/geobench-qi-geo.yaml`、`benchmarks/runner.py`（G-Eval 有効化・`subjective.max_items`・`budget_usd`・`--limit`）、`docs/reproduction-protocol.md` §8、protocol §12 | 本実行 `20261221T150007Z-7c5b2dd1`（30 件 × 12 optimizer × n=3、主観 5 件、4.16297625 USD）と pilot `20261221T144021Z-a208da72`（0.8646135 USD）。`qi_geo` PAWC +0.0202（+23.3%、95% CI [-0.0038, +0.0510]）、主観 +1.27%（95% CI [-0.2095, +0.2286]）→ **部分的一致・結論不能**。詳細は §2.17 |
| #34 | QA と最終整備（S5） | 完了 | 本書（§2.21・§3〜§7）、`docs/owner-runbook.md`、`AGENTS.md`、`documents/schedule.md`、`README.md`、`docs/dod-checklist.md`、`documents/live-validation-checklist.md` | 6 コマンド完走（910 passed / 105 files / 15 documents・0 violations / `owner_check` 22 項目）、混入チェック 163 ファイル・0 件（§5）。新しいテスト・チェックは追加していない。詳細は §2.21 |
| #35 | オーナー検証恒久対応フェーズのトラッキング（S1〜S5） | 完了 | 上記 #30〜#34、`documents/schedule.md` §2.3 | S1〜S5 すべて完了（2026-12-21）。S フェーズの実 API 費用は S4 の 5.02758975 USD のみ（S1〜S3・S5 はオフライン・Fake LLM のみで 0 USD）。全体ゴールの残りは §4（人手待ちの #24〜#29） |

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

### 2.10 #17 web_search 追加課金の確認と pricing 反映

- 判定: **完了**
- 成果物: `configs/pricing.yaml`（`web_search_per_1000_calls_usd: 10.00` とモデル上書き `models.<model-id>.web_search_per_1000_calls_usd`）、`benchmarks/metrics/cost.py`（`execution_cost` の後方互換引数）、`src/qigeo/llm/web_search.py`（`web_search_calls` / `web_search_calls_source`）、`benchmarks/live/runner.py` / `pool_runner.py`（manifest / results に回数と `web_search_cost_usd`）、`tests/unit/test_cost.py` / `test_web_search_client.py`、protocol §6.7

| 受け入れ条件（issue #17） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6（当時 817 passed / 101 files / provenance OK） |
| 料金の出所（URL・確認日）と `gpt-5.4-mini` 固有料金が無い場合の前提を報告 | 完了 | protocol §6.7: GA `web_search` $10.00 / 1k calls + search content tokens（`https://developers.openai.com/api/docs/pricing#built-in-tools` と `.../guides/tools-web-search`、2026-12-21 UTC 確認）。`gpt-5.4-mini` 固有の記載が無いため基準料金を前提値とし、`configs/pricing.yaml` に置いたことを明記 |
| 回数と費用の記録（単価未登録・回数不明は `None` + 警告）、既存の pricing パース互換 | 完了 | `web_search_calls` / `web_search_calls_source`（応答の `web_search_call` 件数、無ければ `search_queries` 本数の代理値）、`web_search_cost_usd`、`execution_cost` の後方互換引数。テストは `tests/unit/test_cost.py`（単価あり/なし、回数あり/不明の合算）と `tests/unit/test_web_search_client.py`（フェイク応答からの回数抽出）で固定（ネットワーク不要） |
| 過去の実測費用の換算表を追記し、既存 manifest は書き換えない | 完了 | protocol §6.7 の換算表（過去分 全フェーズ 1.060059 → 1.480059 USD、下限 42 回）。既存 run の記録額は当時のトークン単価のみのまま |
| API キー・回答本文・第三者本文をコミットしない／`LICENSE` の CRLF を壊さない | 完了 | §5、§6 |

### 2.11 #18 H3: 言い換えクエリセットと H1 カバレッジ評価

- 判定: **完了**
- 成果物: `configs/live-cbx-paraphrases.yaml`（17 本、`source: paraphrase`、`query` / `source` / `note` のみ、QI-GEO 出力を見ずに作成）、`benchmarks/live/qi_geo_h1.py` の `--queries` 切替と source 内訳、`tests/unit/test_live_queries.py` / `tests/unit/test_live_qi_geo_h1.py`、protocol §11.8・§10.2

| 受け入れ条件（issue #18） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 実測の run_id、費用、カバレッジ（QI-GEO・見出し全件・同数、source 別）、妥当性、主クエリとの比較、限界を報告 | 完了 | run `20261221T033326Z-294e2c99`、0.158048 USD（上限 1 USD、最適化 0.07069275 + 判定 0.08735475）、117.6 秒。QI-GEO 2/17（11.8%）、見出し全件 17/17（100%）、同数 12/17（70.6%）、妥当性 5/5、source は全件 `paraphrase`。主クエリ #16（11.8%）と同じ不支持、1 回のみ・非決定性・作成者バイアスを限界として記録（§11.8.4） |
| 言い換え YAML の検証、`--queries` 切替、Fake LLM でネットワーク不要 | 完了 | `test_live_queries.py`（件数・重複・source・GSC 生値なし）、`test_live_qi_geo_h1.py`（`--queries`、source 内訳、manifest / report） |
| 回答本文・診断・GSC 生値・第三者本文をコミットしない／`LICENSE` の CRLF を壊さない | 完了 | §5、§6 |

### 2.12 #19 固定プール H2 本実験

- 判定: **完了**
- 成果物: `configs/live-cbx-full-pool.yaml`（17 クエリ × 12 optimizer × n=3、`max_chars: 6000`、`max_competitors: 4`、`budget_usd: 5.0`、`qi_geo:` 既定値）、`benchmarks/live/article.py`（HTML 木の再帰走査を反復走査に変更、深い入れ子の回帰テスト）、`tests/unit/test_live_pool.py` / `test_live_article.py`、protocol §11.9

| 受け入れ条件（issue #19） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 実測の run_id、費用（上限 5 USD 以内）、評価クエリ数と回答数、optimizer 別指標と派生指標、クエリ別表、スキップ理由、`qi_geo` の編集統計、結論の判定を報告 | 完了 | run `20261221T034350Z-b5f374d3`、1.307671 USD（`web_search` 0.223653 = 呼び出し 0.11 + 検索トークン 0.113653、最適化 0.179851、回答 0.904167）、451.2 秒、9/17 クエリ評価・回答 324 本、スキップ 8（`no_external_citations` 6、`no_competitors_after_fetch` 2）。`pawc` は `identity` 0.8304、`qi_geo` 0.8000（mean_gain -0.0304、WTR 0.4444、クエリ単位ブートストラップ 95% CI [-0.0776, +0.0197]）、`generic_llm` 0.7387、`quotation_addition` 0.0399、`keyword_stuffing` 0.0082。`citation_rate` は全条件 1.0000。`qi_geo` の編集は採用 1（+110 文字）・破棄 4（`protected_section` 2、`anchor_already_edited` 2）。**H2 は支持されない（改善の証拠なし、結論不能）**（§11.9.2・§11.9.5） |
| 失敗・予算超過時は原因と部分結果を報告し、無理に再実行しない | 完了 | 初回試行 `20261221T034129Z-2360ca54` はプール構築中の `RecursionError` で中断（0.036228 USD）。原因（`article.py` の HTML 木の再帰走査）を修正して反復走査にし、回帰テストを追加してから本実行を 1 回だけ完走（失敗試行を含む支出 1.343899 USD、上限 5 USD 以内、§11.9.4） |
| QI-GEO のプロンプト・閾値・ガードレールを H1 の結果に合わせて調整しない | 完了 | `qi_geo:` は §9.3 既定値のまま、ハイパーパラメータ調整なしで実行（§11.9.1、§11.9.5） |
| `LICENSE` の CRLF を壊さない／既存テスト・設定の流儀に合わせる | 完了 | §6、`configs/live-cbx-full-pool.yaml` は `--dry-run` と `test_live_pool.py` で検証 |

### 2.13 #20 保護セクション編集提案の人手レビュー運用とツール

- 判定: **完了**
- 成果物: `benchmarks/live/qi_geo_review.py`（`export` / `apply`、`--dry-run`、`--diagnostics`、`--output`、`--experiments-dir`、`--force`）、`tests/unit/test_live_qi_geo_review.py`（25 件）、`benchmarks/live/qi_geo_h1.py` などで使う `append_addition` の区切り修正、protocol §11.10、README §12.5

| 受け入れ条件（issue #20） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 診断 JSON からレビューキューを書き出し、`approve` の追記だけを適用し、ガードレール再検査・重複適用拒否・`experiments/` 外制限を満たす | 完了 | `export` は `experiments/<run_id>/qi_geo_review.yaml`（`decision: pending` / `reviewer` / `note`、元ブロックの抜粋・`addition`・`grounding`）、`apply` は `approve` のみを連結して `experiments/<run_id>/cbx_candidate_<run_id>.txt` とサマリを出力。適用時に数値・引用・URL・出典ラベル・grounding・局所性を再検査し、アンカー・ブロック本文の不整合と二重適用はエラー。`experiments/` 外は `--force` が必要（§11.10.1・§11.10.4） |
| 提案内容・記事本文を含む出力が `experiments/` 以外の追跡対象ファイルに出ないこと（テストで確認） | 完了 | `test_live_qi_geo_review.py` が `experiments/` 外への書き出し拒否を固定。実データの `experiments/` が無いため合成診断で動作確認（`review_items` 1 件、候補文書 149 → 245 文字、§11.10.8） |
| `append_addition` がブロック末尾の空行の前に追記し、次ブロックとの区切りを保持 | 完了 | `test_append_addition_separator_rules_preserve_original_prefix` で固定（#16 以降の実測は旧挙動で、改行位置が 1 か所異なる旨を §11.10.8 に記録） |
| 変更ファイル、検証結果、設計メモ（コマンド例・ファイル形式）、残課題を報告 | 完了 | protocol §11.10（フロー・ファイル形式・確認観点・ロールバック）、README §12.5（コマンド例）、本書 §4（実レビュー未実施） |

### 2.14 #21 人手 H1 判定キット（盲検シート生成と κ 集計）

- 判定: **完了**
- 成果物: `benchmarks/live/qi_geo_h1_human.py`（`export` / `score`、`--reviewer`、`--seed`、`--llm-judgments`、`--dry-run`、experiments 外は `--force`）、`tests/unit/test_live_qi_geo_h1_human.py`、protocol §11.11、README §12.5

| 受け入れ条件（issue #21） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 盲検シートにクエリの出所・条件名・LLM 判定が入らないことをテストで固定 | 完了 | `export` は `qi_geo_h1_human_r<reviewer>.csv`（`query_id` / `query` / `covered` / `matched_gap_index` / `note`）と `qi_geo_h1_human_candidates.md` を書き、出所・条件名・LLM 判定・H1 仮説・run メタを含めない。行は固定 seed でシャッフル。テストで漏れないことを固定（§11.11.3） |
| 回収結果の集計（カバレッジ・一致率・Cohen's κ・不一致・LLM 比較）と入力検証 | 完了 | `score` は `qi_geo_h1_human_score.json` と `qi_geo_h1_human_report.md` を出力。κ は標準ライブラリのみの自前実装（完全一致 1・完全不一致 -1・未定義 null を手計算値でテスト）。欠損・不正値・重複 ID・2 名の ID 集合不一致などはファイルを書かずエラー（§11.11.3・§11.11.4） |
| 生成物（クエリ文字列・ギャップ説明を含む）が `experiments/` 以外の追跡ファイルに出ない | 完了 | `experiments/` 外への書き出し拒否をテストで固定。合成診断・合成 CSV で `export` → `score` を確認（§11.11.6） |
| `LICENSE` の CRLF を壊さない／変更ファイル・検証結果・コマンド例・残課題（人手 2 名の判定結果の回収待ち）を報告 | 完了 | §6、protocol §11.11、README §12.5、本書 §4 |

### 2.15 #22 次期検証のドキュメント整備と完了確認

- 判定: **完了**
- 成果物: `README.md`（§2 H1〜H4 の現状、§10 非コミット対象、§12.5 レビュー・人手判定の手順と現状、§13、§14.3・§14.4）、`docs/live-validation-protocol.md` 第 6 版（§6.7・§10.1・§10.2・§11.0）、本書、`documents/schedule.md`（R6 完了・最終検証）、`documents/live-validation-checklist.md`、`docs/dod-checklist.md`（件数のみ更新）。`documents/plan.md` は変更なし（矛盾なしを確認）

| 受け入れ条件（issue #22） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6（当時 817 passed / 101 files / provenance OK） |
| #17〜#22 が根拠付きで完了として記録され、未実施事項が明記されている | 完了 | §2（#17〜#22 の受け入れ条件と根拠）、§3（費用）、§4（未実施・制約）、§2.16（#23 更新用サマリ） |
| 追跡ファイルへの秘密情報・外部データ・レビュー/盲検シート内容の混入が 0 件 | 完了 | §5（12 項目のチェック、混入 0 件） |

### 2.16 #23（次期検証トラッキング）更新用の完了サマリ

- 判定: **完了**（R1〜R6 のタスク #17〜#22 はすべて完了。全体ゴールの残りは §4）
- タスクチェックリスト更新用の 1 行サマリ:

| issue | 結果（1 行） |
|---|---|
| #17 | `web_search` の GA 料金（$10 / 1k calls、確認日 2026-12-21 UTC、前提値）を pricing に反映し、回数・費用の記録と過去分換算表を追加 |
| #18 | 言い換えクエリ 17 本で H1 パイロットを実行（run `20261221T033326Z-294e2c99`、0.158048 USD、カバレッジ 11.8%、見出し同数 70.6%、H1 不支持） |
| #19 | 固定プール H2 本実験を完走（run `20261221T034350Z-b5f374d3`、1.307671 USD、9 クエリ評価・回答 324 本、`qi_geo` は `identity` 比 `pawc` -0.0304 で 95% CI が 0 を含み改善の証拠なし） |
| #20 | 保護セクション編集のレビューキュー書き出し・承認分適用ツールを実装（`export` / `apply`、ガードレール再検査、`experiments/` 外制限、`append_addition` の区切り修正） |
| #21 | 人手 H1 判定キット（盲検シート + 候補一覧の `export`、カバレッジ・Cohen's κ の `score`）を実装（判定結果の回収は未実施） |
| #22 | README・protocol 第 6 版・本書・schedule・DoD 件数を整備し、最終検証 817 passed / 101 files / provenance OK・混入 0 件を確認 |

### 2.17 #33 GEO-Bench 上での QI-GEO 再現実験（S4）

- 判定: **完了**
- 成果物: `configs/geobench-qi-geo.yaml`（GEO-Bench test 30 件・seed 42・12 optimizer・n=3・
  `subjective.enabled: true` / `max_items: 5` / `budget_usd: 15.0`）、`benchmarks/runner.py`
  （G-Eval 有効化、`subjective.max_items`、`budget_usd` ガード、`--limit` /
  `--experiments-dir`）、`benchmarks/metrics/subjective.py`（parse の引用番号誤認と
  `max_tokens` 切れの修正）、`tests/unit/test_runner_config.py`・
  `tests/unit/test_subjective.py`・`tests/integration/test_runner.py`、
  `docs/reproduction-protocol.md` §8、`docs/live-validation-protocol.md` §12、README、AGENTS.md
- 実行条件: `gpt-5.4-mini`、temperature 0.7、n=3、回答生成・最適化・G-Eval 判定で共通。
  データは GEO-Bench test split 1,000 件から固定 seed 42 で先頭 30 件。主観 G-Eval は
  先頭 5 件の対象文書のみ（baseline と各 12 optimizer の optimized を 7 観点 × 3 回答で採点）。
- 実行記録: pilot `20261221T144021Z-a208da72`（`--limit 3`、0.8646135 USD、
  1,177.28 s、baseline 9 + optimized 108 = 117 回答）、本実行 `20261221T150007Z-7c5b2dd1`（30 件、4.16297625 USD、
  4,365.61 s、90 回答 baseline + 1,080 回答 optimized = 1,170 回答、error なし）。
  記録費用の合計 5.02758975 USD（上限 15 USD/実行、`web_search` 不使用、pilot と
  キャッシュ共有）。実請求額は未確認。
- 結果（`qi_geo`、本実行）: PAWC 0.0866 → 0.1067（+0.0202、+23.3%、クエリ単位
  ブートストラップ 95% CI [-0.0038, +0.0510]）、`word_count_impression` 0.1214 →
  0.1513（+0.0299、+24.7%）、`citation_rate` 0.7222 → 0.7667（+4.44pt、+6.2%）、
  PAWC WTR 0.60 / WCP -0.0944 / DR 0.0006。主観 G-Eval（5 件）2.9905 → 3.0286
  （+0.0381、+1.27%、95% CI [-0.2095, +0.2286]、WTR 0.80）。QI-GEO は英語文書
  30/30 件で段階 01〜08 を完走（編集適用 78・破棄 61、`anchor_already_edited` 40 /
  `claim_changed` 18 / `number_added` 3、合計 +17,857 文字）。**論文の主張（PAWC
  +15.9%、主観 +17.6%、cited rate 0.657→0.726）とは点推定の方向が一致するが、CI は
  0 を含み主観の大きさと WTR 0.70 は再現できなかった（部分的一致・結論不能）**。
- 受け入れ条件（issue #33）:

| 受け入れ条件 | 判定 | 根拠 |
|---|---|---|
| 論文条件の整理・実行計画・費用見積り | 完了 | `docs/reproduction-protocol.md` §8.1〜§8.3、事前概算 pilot 0.8〜1.6 USD / 本実行 6〜15 USD（上限 15） |
| G-Eval をランナーから実行・Fake LLM テスト | 完了 | `benchmarks/runner.py`、`tests/integration/test_runner.py`（subjective 有効・無効・差分・max_items・budget 超過）、`tests/unit/test_subjective.py`（parse 修正） |
| `configs/geobench-qi-geo.yaml`・設定検証テスト | 完了 | `tests/unit/test_runner_config.py`、`tools/owner_check.py` の dry-run 対象に追加 |
| `limit` 小規模確認 → 本実行 | 完了 | pilot `20261221T144021Z-a208da72`（3 件）→ 本実行 `20261221T150007Z-7c5b2dd1`（30 件、error なし） |
| 客観・派生・主観・費用の集計と論文比較 | 完了 | `docs/reproduction-protocol.md` §8.4〜§8.5、`docs/live-validation-protocol.md` §12.4〜§12.5 |
| ドキュメント更新 | 完了 | reproduction-protocol §8、live-validation-protocol 第 7 版 §12、README、AGENTS.md、本書、dod-checklist |
| Fake LLM・ネットワーク不要のテスト | 完了 | 910 passed（#33 時点。`--online` 追加後 919、`page_report.py` 追加後 969 passed、最終確認は §6）、既存テストを壊さない |

### 2.18 #30 ドキュメント整合チェックの恒久化（S1）

- 判定: **完了**
- 成果物: `tools/check_docs_consistency.py`（標準ライブラリのみ・ネットワーク不要）、`tests/unit/test_docs_consistency.py`（21 件）、`docs/implementation-plan.md` の古いパス 2 件の修正、`README.md` §12.1・`AGENTS.md` §5・§6 へのコマンド追記
- 検査内容（`tools/check_docs_consistency.py` の docstring と同名の 4 種類）:
  - 相対リンクのリンク先が存在すること（Markdown の `[...](...)` 形式。外部 URL・アンカー・サイト絶対パス・`experiments/`・`.cassettes/`・プレースホルダは除外。画像とフェンス内コードも除外）
  - バッククォート内のリポジトリパス（`benchmarks/`・`src/qigeo/`・`configs/`・`tools/`・`tests/`・`documents/`・`docs/`・`third_party/`）の存在。`::symbol`・`:line` の接尾辞は除いて検査し、`docs/GEO/...`・`experiments/` などは対象外
  - `docs/live-validation-protocol.md` の `§N` / `§N.M` / `§N.M.K` が同名の見出しに存在すること（同じ行に他の文書名があればその文書の見出しで解決）
  - issue 一覧: `documents/schedule.md` §2.3 の issue が `AGENTS.md` §3.4 の完了/オープンどちらかにあり、S 表の状態列（`完了` / それ以外）ごとに完了/オープン一覧と一致し、`AGENTS.md` §3.4 のオープン issue が §2.3 に載り、§2.2（R 表）は完了一覧に、§3.5 の優先項目はオープン一覧にあること

| 受け入れ条件（issue #30） | 判定 | 根拠 |
|---|---|---|
| ドキュメントの整合をコマンド 1 つで検査できる | 完了 | `uv run python tools/check_docs_consistency.py` → `OK: 15 documents checked, 0 violations`（exit 0）。違反時は種類・ファイル・行を列挙して exit 1 |
| 相対リンク切れを検出 | 完了 | `test_relative_links_point_to_existing_files`、`test_broken_relative_link_is_reported` |
| バッククォートのリポジトリパスを検査（プレースホルダ・glob・接尾辞・フェンス内は除外） | 完了 | `test_backticked_paths_must_exist`、`test_existing_backticked_paths_with_suffixes_pass`、`test_backtick_exclusions_are_skipped`、`test_fenced_code_blocks_are_not_checked` |
| `docs/live-validation-protocol.md` の節参照を検査 | 完了 | `test_section_references_must_exist`、`test_section_references_to_other_documents_use_their_headings`、`test_section_references_outside_protocol_are_not_checked` |
| `AGENTS.md` §3.4・§3.5 と `documents/schedule.md` §2.2・§2.3 の issue 一覧を検査 | 完了 | `test_matching_issue_lists_pass`、`test_completed_s_row_must_be_closed_in_agents`、`test_pending_s_row_must_be_open_in_agents`、`test_issue_only_in_schedule_is_reported`、`test_issue_only_in_agents_is_reported`、`test_r_table_issue_must_be_closed_in_agents`、`test_priority_issue_must_be_in_open_list` |
| 既存ドキュメントの不整合を修正し、テストで 0 件を固定 | 完了 | `test_real_repository_documents_have_no_violations`、`test_cli_exits_zero_and_prints_ok`、`test_cli_exits_one_and_lists_violations`、`test_out_of_scope_documents_are_not_checked`。21 件（ネットワーク不要の合成リポジトリ） |
| 新しいルールが実際の文書に矛盾を起こさない | 完了 | #33 のクローズで S 表と §3.4 の不整合を検出したため、bf86c49 で S 表の状態列ごとに完了/オープンを突き合わせる形に更新（テスト 2 件追加） |

### 2.19 #31 オーナー向けワンストップ検証（S2）

- 判定: **完了**
- 成果物: `tools/owner_check.py`（`--skip-tests`・`--json`）、`docs/owner-runbook.md`（①〜⑥ の 1 枚手引き）、`tests/unit/test_owner_check.py`（22 件）、`README.md` §11.5・§12.5・§13、`AGENTS.md` §4・§5
- 構成（4 グループ 22 項目。すべてオフライン・API キー不要・費用 0）:
  - [1/4] 環境（7 項目）: `uv`・Python 3.12 と検証コマンド 5 本（`ruff check .`・`ruff format --check .`・`pytest -q`・`tools/verify_provenance.py`・`tools/check_docs_consistency.py`）。`--skip-tests` で `pytest` を省く
  - [2/4] 設定の妥当性（11 項目）: 9 設定の `--dry-run`（`configs/smoke.yaml`・`configs/real-smoke.yaml`・`configs/geobench-qi-geo.yaml`・`configs/default.yaml`・`configs/live-cbx.yaml`・`configs/live-cbx-pool.yaml`・`configs/live-cbx-qi-geo.yaml`・`configs/live-cbx-full-pool.yaml`・`configs/live-cbx-qi-geo-h1.yaml`）と、`configs/pricing.yaml`・`configs/live-cbx-queries.yaml` の読み込み
  - [3/4] `experiments/` の状態（1 項目）: 種類（smoke / geobench / live / pool / h1）・manifest・`error`・記録費用・開始時刻・`qi_geo` 診断の有無。無ければ「まだ実行なし」
  - [4/4] 機構のオフライン演習（3 項目。一時ディレクトリのみ・Fake LLM・費用 0）: (a) 保護セクションの `export` → `approve` → `apply`、(b) H1 人手判定の `export` × 2 → 合成 CSV → `score`、(c) Fake LLM スモーク（`benchmarks/runner.py --config configs/smoke.yaml`）

| 受け入れ条件（issue #31） | 判定 | 根拠 |
|---|---|---|
| オフライン・費用 0・API キー不要で 1 コマンド検証できる | 完了 | `uv run python tools/owner_check.py` → 結果 ✅ 22 / ❌ 0 / ⏭ 0（exit 0）。すべて ✅ なら exit 0、❌ があれば exit 1 |
| 検証コマンド・設定の `--dry-run`・`experiments/` 一覧をまとめて確認 | 完了 | §2.19 の構成。[1/4] の 5 コマンドと [2/4] の 9 設定は #33 で `configs/geobench-qi-geo.yaml` を追加して 22 項目になった |
| 機構の演習がリポジトリの `experiments/` を汚さない | 完了 | 演習は一時ディレクトリのみで行う（`test_drill_checks_run_all_three_under_temporary_directory` など） |
| 失敗時に「次にやること」を出す（人間向けと JSON） | 完了 | `test_main_reports_failure_exit_code_one_and_next_steps`、`test_main_json_failure_sets_ok_false_and_hints`、`test_main_json_shape_and_exit_zero_without_experiments` |
| オーナー向けの 1 枚手引きがある | 完了 | `docs/owner-runbook.md`（① オフライン確認 → ② 安い順の実測メニュー → ③ 人手作業 → ④ 結果の読み方 → ⑤ トラブル → ⑥ 禁止事項） |

### 2.20 #32 承認済み編集を H2/H1 計測に反映（S3）

- 判定: **完了**
- 成果物: `apply_approved_edits` / `build_review_record`（`benchmarks/live/qi_geo_review.py`。CLI の出力は不変）、`benchmarks/live/pool_runner.py` と `benchmarks/live/qi_geo_h1.py` のトップレベル任意キー `review_file`、`configs/live-cbx-qi-geo.yaml`・`configs/live-cbx-full-pool.yaml`・`configs/live-cbx-qi-geo-h1.yaml` のコメント例、protocol §11.10.9、README §12.5、`docs/owner-runbook.md`、テスト 27 件（`tests/unit/test_live_pool.py`・`tests/unit/test_live_qi_geo_h1.py`・`tests/unit/test_live_qi_geo_review.py`）
- 挙動: `review_file` を指定すると、`qi_geo` の最適化のあとにその実行の診断と `review_file` を照合し、`approve` の追記だけを適用した文書で回答を生成する。`pool_runner.py` は `optimizers` に `qi_geo` と `qi_geo.diagnostics: true` が必要（設定検証で拒否）。`source_id`・アンカー・ブロック本文・基準/最適化文書の不一致はエラーで停止し、承認済みでもガードレール再検査で拒否した項目はスキップして記録する。`manifest.json` と `results.jsonl` の `optimized_document` に `review`（適用件数、レビュー YAML のパスと SHA-256、承認・却下・未承認・ガードレール拒否の件数）、診断 JSON に `review_applied` を記録。未指定時は従来どおりで `review` は `null`。

| 受け入れ条件（issue #32） | 判定 | 根拠 |
|---|---|---|
| 承認済みの保護セクション編集を H2/H1 の計測に反映できる | 完了 | `review_file` 経由で適用し、`manifest.json` / `results.jsonl` / `report.md`（「承認済み編集 (review_file)」行）で確認できる（protocol §11.10.9） |
| 未承認・不一致・ガードレール違反を安全側に倒す | 完了 | `approve` 以外は適用しない。構造不一致はエラー、ガードレール再検査で拒否した項目はスキップして件数を記録（テストで固定） |
| 既存の動作を変えない | 完了 | `review_file` 未指定時は `review: null` で従来どおり。`qi_geo_review.py export` / `apply` の CLI 出力は不変 |
| 実データのレビュー結果をコミットしない | 完了 | レビュー YAML・候補文書は `experiments/` のみ。追跡されているのは実装・テスト・コメント例のみ（§5） |
| `LICENSE` の CRLF を壊さない／既存テストを壊さない | 完了 | §6 |

### 2.21 #34 QA と最終整備（S5）

- 判定: **完了**
- 成果物: `docs/owner-runbook.md`（GEO-Bench 再現・`budget_usd`・`--limit`・`review_file`・費用目安）、`AGENTS.md`（§3.4・§3.5・§5・§7）、本書（§2.18〜§2.22・§3〜§7）、`documents/schedule.md`（S5 完了）、`documents/live-validation-checklist.md`（件数）、`docs/dod-checklist.md`（件数）、`README.md`（§2・§12.1・§12.5・§13）、`docs/live-validation-protocol.md` §11.0 の費用行
- 最終確認の 6 コマンド（結果は §6）、混入チェックは §5。テスト・チェッカーのルールは追加していない（908 → 910 passed は bf86c49 で追加したチェッカーのテスト 2 件）。`LICENSE`（GPL-3.0-or-later）と `third_party/geo_optim/LICENSE`（SHA-256 `1eb85fc9…`、CRLF）は変更していない。

| 受け入れ条件（issue #34） | 判定 | 根拠 |
|---|---|---|
| `uv run python tools/owner_check.py`（`--skip-tests` なし）が全項目 ✅ | 完了 | 結果 ✅ 22 / ❌ 0 / ⏭ 0（exit 0） |
| `uv run python tools/check_docs_consistency.py` が 0 件 | 完了 | `OK: 15 documents checked, 0 violations`（exit 0） |
| `docs/owner-runbook.md` を最終化（`review_file`・GEO-Bench 再現・`--dry-run`/`--limit`・`budget_usd`・費用目安） | 完了 | ② の表に GEO-Bench 再現を追加して L2 を 5 番にし、前提の費用目安と ④ の結果の読み方・⑤ に主観 G-Eval の項を追加。① に 22 項目の内訳を明記 |
| `AGENTS.md` を更新（§3.1・§3.2・§3.4・§3.5・§5・§7・最終検証） | 完了 | §3.4 を #30〜#35 完了一覧・オープンは人手待ちの #24〜#29 のみにし、§3.5 は人手待ち優先順と GEO-Bench 延長の 2 項目。§5 を 6 コマンドにし、§7 に S5 の行を追加 |
| `documents/qi-geo-checklist.md` に S フェーズを追記 | 完了 | §2 の一覧と §2.18〜§2.22、§3 の費用合計 7.58959575 USD、§5 混入チェック、§6 6 コマンドの結果 |
| `documents/schedule.md` の S5 を完了にし、注記を整合 | 完了 | S 表 S5 を `完了` にし、見出し・注記の issue 番号は §3.4 の一覧と一致させた（`check_docs_consistency` で検査） |
| `README.md` §2・§12.5・§13 を最終化 | 完了 | 恒久対応フェーズの記載（§2）、最終確認 6 コマンド（§12.1）、GEO-Bench の `budget_usd` と `--limit`（§12.5）、主要ドキュメントの説明更新（§13）。§1 の目的記述は変更していない |
| 混入チェック（`.env`・`experiments/`・API キー・GSC 生値・第三者本文・実記事本文・レビュー/盲検シート・GEO-Bench データ本文） | 完了 | §5（13 項目、追跡 163 ファイル、混入 0 件） |
| 最終確認 6 コマンドが完走し、`LICENSE` を変えない | 完了 | §6。`LICENSE` と `third_party/geo_optim/LICENSE` のハッシュ・CRLF は不変（`verify_provenance.py` OK） |

### 2.22 #35（恒久対応フェーズのトラッキング）更新用の完了サマリ

- 判定: **完了**（S1〜S5 のタスク #30〜#34 はすべて完了。全体ゴールの残りは §4）
- タスクチェックリスト更新用の 1 行サマリ:

| issue | 結果（1 行） |
|---|---|
| #30 | ドキュメント整合の自動チェック（リンク・パス・節参照・issue 一覧）を追加し 21 テストで固定。既存の不整合 2 件を修正し 0 violations |
| #31 | `tools/owner_check.py`（4 グループ 22 項目、オフライン・費用 0）と `docs/owner-runbook.md`（1 枚手引き）を追加し 22 テストで固定 |
| #32 | 承認済みの保護セクション編集を `review_file` で H2/H1 計測に反映（構造検証・ガードレール再検査・manifest/診断記録）し 27 テストを追加 |
| #33 | GEO-Bench test 30 件 × 12 optimizer × n=3 で再現実験（pilot 0.8646135 + 本実行 4.16297625 = 5.02758975 USD）。`qi_geo` PAWC +23.3%・主観 +1.27%、**部分的一致・結論不能** |
| #34 | 6 コマンド完走（910 passed / 105 files / 15 documents・0 violations / `owner_check` 22 項目）と混入 0 件を確認し、runbook・AGENTS.md・本書・schedule・README・DoD の古い記述と数値を更新。テスト追加なし |

---

## 3. 費用の合計（実 API）

すべて 2026-12-21 の実 API 実行（ライブ検証 #3・#4 は 2026-12-20）。#17 以前の記録はトークン単価のみ、#17 以降の #19 は `web_search` 追加課金を含む。

| issue | 内容 | `run_id` | 費用 (USD) | 備考 |
|---|---|---|---:|---|
| ライブ #3/#4 | ベースライン・反復確認・スキャン・固定プール比較 | 複数 | 0.355217 | `documents/live-validation-checklist.md` §3。トークン単価のみ |
| #11 | H1 パイロット初回 | `20261221T002720Z-c975831f` | 0.245183 | トークン単価のみ（`web_search` 不使用） |
| #15 | H1 再評価 | `20261221T005119Z-bca518bd` | 0.176025 | 同上 |
| #16 | H1 再評価（追記型編集） | `20261221T011027Z-c7fb4a20` | 0.160026 | 同上 |
| #12 | H2 固定プール・パイロット | `20261221T012404Z-81afe353` | 0.123608 | 記録はトークン単価のみ（旧 run） |
| #18 | H3 言い換えクエリ H1 | `20261221T033326Z-294e2c99` | 0.158048 | トークン単価のみ（`web_search` 不使用） |
| #19 | H2 固定プール本実験 | `20261221T034350Z-b5f374d3` | 1.307671 | `web_search` 追加課金 0.11 USD を含む |
| #19 | 失敗試行（`RecursionError`） | `20261221T034129Z-2360ca54` | 0.036228 | `web_search` 2 クエリを含む（回数は未記録） |
| #33 | GEO-Bench QI-GEO 再現 pilot（limit 3） | `20261221T144021Z-a208da72` | 0.864614 | トークン単価のみ（`web_search` 不使用） |
| #33 | GEO-Bench QI-GEO 再現 本実行（limit 30） | `20261221T150007Z-7c5b2dd1` | 4.162976 | 同上。pilot とキャッシュ共有 |
| | **合計（記録額）** | | **7.589596** | |

S フェーズ（issue #30〜#35）で実 API を使うのは S4（issue #33）のみ。S1（#30）・S2（#31）・S3（#32）・S5（#34）はオフライン・Fake LLM のみで、費用は 0 USD である。全フェーズの記録額は 7.58959575 USD（うち従来の 2.562006 USD に #33 の 5.02758975 USD を加えたもの、実請求額は未確認）。

内訳:

- #19 本実験 1.307671 USD = `web_search` 0.223653 USD（呼び出し 11 回 × $10/1k = 0.110000 + 検索回答トークン 0.113653）+ 最適化 0.179851 USD + 回答生成 0.904167 USD（§11.9.4）。#19 の失敗試行を含む支出は 1.343899 USD。
- #18 0.158048 USD = 最適化 0.07069275 USD + 判定 0.08735475 USD（記録値 0.1580475、§11.8.4）。
- ライブ検証 0.355217 USD = 0.116060 + 0.020340 + 0.048860 + 0.169957（`documents/live-validation-checklist.md` §3）。

検算: `0.245183 + 0.176025 = 0.421208`、`+ 0.160026 = 0.581234`、`+ 0.123608 = 0.704842`、`+ 0.355217 = 1.060059`（従来の合計）。`1.060059 + 0.158048 = 1.218107`、`+ 1.307671 = 2.525778`、`+ 0.036228 = 2.562006 USD`。 これに #33 の pilot `0.8646135` と本実行 `4.16297625` を加え、`2.562006 + 0.8646135 + 4.16297625 = 7.58959575 USD`（表示は小数 6 桁）。

- **#17 の換算表による旧 run の `web_search` 追加課金**: protocol §6.7 の下限換算で旧フェーズ（ライブ検証 + QI-GEO）の 1.060059 USD に約 +0.42 USD を足すと 1.480059 USD。これを加えた概算は `1.480059 + 0.158048 + 1.343899 = 2.982006 USD`（約 2.98 USD）。#19 の 0.11 USD は 1.307671 USD に含まれるため二重計上しない。これに #33 の 5.02758975 USD を加えた全フェーズの概算は 8.00959575 USD（約 8.01 USD、実請求額は未確認）。
- 記録額は当時の `configs/pricing.yaml` の単価による概算で、ページ取得の通信費は含まない。`web_search` の $10/1k calls は確認日 2026-12-21 UTC の GA 料金で、`gpt-5.4-mini` 固有料率は未公表のため前提値（要確認、§6.7）。実請求額は未確認。
- 各実行の事前見積と上限: #11 0.857781（上限 1）、#15・#16 0.940783（上限 1）、#12 0.200163（上限 1）、#18 0.9407835（上限 1）、#19 3.009785（上限 5）、#33 pilot 0.8〜1.6・本実行 6〜15（上限 `budget_usd: 15.0`、`web_search` 不使用）。いずれも上限以内で実行した。
- ライブ検証フェーズの 0.355217 USD には #3 の補足確認（約 0.0046 USD、protocol §6.6）を含まない。これを含める記録額は約 2.5666 USD。
- 生データ・診断・最適化文書・レビューキュー・盲検シートは `experiments/<run_id>/` にのみあり、リポジトリには集計・手順・短い引用のみを残す。

---

## 4. 未実施・制約

恒久対応フェーズ（#30〜#35）で解消したのは、ドキュメント整合の自動検査（#30）、オーナー向けのオフライン確認と手引き（#31）、承認済み編集の計測反映（#32）、GEO-Bench 再現の 1 回実施（#33）、最終整備（#34）である。以下は未実施のままで、人手（`human-action`）の #24〜#29 として残る。

- **人手 2 名による H1 の独立判定の実施・回収は未実施**。LLM 判定は主クエリ 3 回・言い換え 1 回とも **H1 不支持**だが暫定であり、クエリの出所・H1 の仮説を見せない独立判定と不一致時の裁定・一致度（Cohen's κ）が残る。盲検シート生成と κ 集計のキットは #21 で整備した（protocol §9.5.1・§11.5・§11.11）。
- **H1 判定は非決定的**。同じ記事・同じクエリセット・同じ判定モデル・変更しない事前登録基準でも、上位 5 ギャップの選定と LLM 判定の変動によりカバレッジは 47.1%（#11）→ 41.2%（#15）→ 11.8%（#16）、言い換えセットで 11.8%（#18）と変動した。1 回の実行で能力を断定せず、複数反復と held-out クエリが必要（protocol §11.5・§11.8.4）。
- **保護セクションへの編集は自動採用しない**。H1 #16・#18、H2 #12・#19 の各 5 試行のうち 2〜3 試行が `protected_section` で破棄され `review_required` が立った。ガードレールは事前登録のまま緩めていない。人手レビュー手順とツールは #20 で整備した（`benchmarks/live/qi_geo_review.py`、protocol §11.10）が、実データの `experiments/` が無いため合成診断での動作確認に留まり、実レビューと候補文書のコンテンツゲート投入は未実施。
- **H3 の本格検証は未実施**。言い換えクエリセット `configs/live-cbx-paraphrases.yaml`（17 本）と、それを使った H1 パイロット 1 回（#18、§11.8）までは実施したが、最適化による改善効果が表現変化下で維持されるか（H2 側の評価）は未検証。
- **H4 の本格検証は未実施**。日本語の実ページ・実クエリでのパイロット（本フェーズ）は行ったが、原論文の数値との直接比較はデータセット・指標・モデルの違いから行わない（protocol §9.5.2）。
- **GEO-Bench 再現（#33）は 30/1,000 件のサブセット・主観 5 件・1 回実行**。ExtendedGEOBench と multi-query ×5 は未実施、回答生成・判定は同じ `gpt-5.4-mini`、QI-GEO は公式実装非公開のため自前実装。`qi_geo` の点推定（PAWC +23.3%、主観 +1.27%、cited rate +4.44pt）は論文と同方向だが、クエリ単位ブートストラップ 95% CI が PAWC・主観とも 0 を含み、主観 +17.6% と WTR 0.70 は再現できなかった（部分的一致・結論不能）。追試（件数・反復・主観サンプルの増加、独立 judge）は未実施で、issue も未作成。詳細は `docs/reproduction-protocol.md` §8.5。
- **H2 本実験は 1 回のみで、再現性確認が未実施**。17 クエリ × 12 optimizer × n=3 を 1 回完走した（#19、9 クエリ評価・回答 324 本、§11.9）。`qi_geo` は `identity` 比 `pawc` -0.0304（95% CI [-0.0776, +0.0197]）で改善の証拠なし（結論不能）。固定プール条件では `citation_rate` が全条件 1.0000 の天井になり、差は `word_count_impression` と `pawc` にしか現れない。評価 9 クエリ・編集採用 1 件（+110 文字）で検出力は限られ、独立 2 回目の実行とクエリ・反復の増加が残課題。プールは実行ごとにライブ `web_search` の引用から作り直されるため、#4・#12 と評価クエリの重なりは限られる（§11.9.5）。
- **L2（公開後の前後比較）は未実施**。対象記事の改稿は別リポジトリ・サイト側のコンテンツゲートを通す必要があり、費用の承認も必要（28 日で約 9.18 USD・上限 15 USD、44 日延長で約 19.23 USD・上限 25 USD は提案値。protocol §8）。
- **`web_search` 追加課金は #17 以前の記録では未算入**。#17 で `configs/pricing.yaml` に `web_search_per_1000_calls_usd: 10.00`（確認日 2026-12-21 UTC、`gpt-5.4-mini` 固有料金は公式表に無いため GA `web_search` の既定料金を前提）を追加し、ランナーは呼び出し回数と費用を記録する。過去の実行は記録を書き換えず、換算表（protocol §6.7、旧 run 約 +0.42 USD）で補足した。実請求額は未確認。
- **H2 は先頭 6,000 文字のみ**。固定プール条件（protocol §7）に合わせて対象記事を先頭 6,000 文字に切り詰めた（`truncated: true`、保持後 SHA-256 `a70917c61297…`）。記事後半 6,000 文字以降は H1（全文 20,181 文字）でのみ扱った。
- **記事本文の修正は本リポジトリから行わない**。本番記事は公開済みで、編集はサイト側の別リポジトリとコンテンツゲートを通す（protocol §5.1）。
- **主張保持チェックは LLM 判定**。`require_claim_check` はルーブリック付き LLM 判定で、人手スポットチェックは未実施。数値・引用・URL・出典ラベルの創作禁止と局所性は決定論的検証。
- **診断・最適化文書・回答本文・第三者本文・GSC 生値・API キー・レビューキュー・盲検シート・集計結果はコミットしない**。`experiments/` と `.env` は `.gitignore` 対象（§5）。

---

## 5. 秘密情報・外部データの混入チェック（2026-12-21 実行）

対象は追跡ファイル 163 ファイル（issue #34 時点。本書を含む）。issue #22 時点の 156 ファイルから、恒久対応フェーズで `AGENTS.md` と S1〜S4 の 6 ファイル（`tools/check_docs_consistency.py`、`tests/unit/test_docs_consistency.py`、`tools/owner_check.py`、`tests/unit/test_owner_check.py`、`docs/owner-runbook.md`、`configs/geobench-qi-geo.yaml`）を追加した（GEO-Bench のデータ内容・回答・最適化文書・API キーは含まない）。リポジトリは public であるため、追跡ファイルは公開前提で確認した。本書は検索パターンと検索例を引用しているため、一部の件数には本書自身の記載が含まれる（注記を参照）。

| # | 対象 | 検索コマンド | 該当件数 | 判定 |
|---|---|---|---|---|
| 1 | 追跡ファイルに `.env` / `experiments/` / `.cassettes/` / `__pycache__` / `.pyc` が含まれない | `git ls-files \| grep -nE '(^\|/)\.env\|^experiments/\|\.cassettes\|__pycache__\|\.pyc$'` | 0 | 混入なし（`.gitignore` に `experiments/`、`.cassettes/`、`.env`、`__pycache__/` あり） |
| 2 | API キー様文字列（`sk-` / `sk-proj-`） | `git ls-files -z \| xargs -0 grep -lE 'sk-(proj-)?[A-Za-z0-9_-]{8,}'` | 0 ファイル | 混入なし |
| 3 | `Bearer` + 長文字列 | `git ls-files -z \| xargs -0 grep -lE 'Bearer [A-Za-z0-9._-]{16,}'` | 0 ファイル | 混入なし |
| 4 | `OPENAI_API_KEY=` への実値代入 | `git ls-files -z \| xargs -0 grep -lEi 'OPENAI_API_KEY[=:][[:space:]]*["\x27]?[A-Za-z0-9_-]{8,}'` | 0 ファイル | 混入なし。README の例は `export OPENAI_API_KEY="..."` のみ |
| 5 | GSC 生値（`impressions` / `clicks` / `ctr` / `position` と数値の組） | `git ls-files -z \| xargs -0 grep -nEi '(impressions\|clicks\|ctr\|position)[^a-zA-Z]{0,4}[:=]?[[:space:]]*[0-9]'` | 9 行（7 ファイル。うち 1 行は本書） | 混入なし（画面の内訳を下に記載） |
| 6 | GSC 取得 JSON の断片 | `git ls-files -z \| xargs -0 grep -lE '"(rows\|startDate\|endDate\|dimensionFilterGroups)"'` | 0 ファイル | 混入なし（取得条件は protocol §2.2 と `benchmarks/live/queries.py` の説明文のみ） |
| 7 | クエリセットへの数値混入 | `configs/live-cbx-queries.yaml` の目視と `tests/unit/test_live_queries.py::test_load_queries_rejects_unknown_entry_key` | キーは `query` / `source` / `note` のみ | 許容。クエリ文字列（例 `cbx 大麻`）は設計上コミットする。表示回数・クリック数・順位は入れていない |
| 8 | 第三者の本文 | `git ls-files \| grep -vE '\.(py\|md\|yaml\|yml\|txt\|toml\|lock\|json\|csv)$'` と `git ls-files \| grep -cE '\.(html\|htm\|json)$'` | 非コード 5 ファイル（`.gitattributes` / `.gitignore` / `.python-version` / `LICENSE` / `third_party/geo_optim/LICENSE`）、HTML・JSON 0 ファイル | 混入なし。取得した第三者の HTML・JSON は追跡していない |
| 9 | 対象記事の本文 | `git ls-files -z \| xargs -0 grep -nE 'おすすめ商品\|CBXランキング\|ページ Version'` | 11 行（5 ファイル。うち 2 行は本書） | 混入なし（内訳を下に記載） |
| 10 | 開発用 URL・内部ホスト名 | `git ls-files -z \| xargs -0 grep -lEi 'localhost\|127\.0\.0\.1\|(stg\|dev\|internal\|staging)\.(thch\|routeflags)'` | 2 ファイル（本書と `documents/live-validation-checklist.md` の記載） | 混入なし（ヒットは検索パターンの記載のみ） |
| 11 | リポジトリ公開設定と記述の整合 | `gh repo view smapira/query-implied-geo-benchmark --json visibility -q .visibility` | `PUBLIC` | 確認済み。README §10 の公開前提の記述と一致 |
| 12 | レビューキュー・盲検シート・スコアの内容（生成ファイルとその中身） | `git ls-files \| grep -E 'qi_geo_review\.ya?ml\|qi_geo_h1_human_[^/]*\.(csv\|json\|md)\|cbx_candidate_.*\.txt\|\.(csv\|xlsx)$'` と `git ls-files -z \| xargs -0 grep -lE '^query_id,query,covered\|^decision: (approve\|reject\|pending)'` | 0 ファイル | 混入なし。追跡されている該当名は実装・テストの 4 ファイル（`benchmarks/live/qi_geo_review.py`、`benchmarks/live/qi_geo_h1_human.py`、`tests/unit/test_live_qi_geo_review.py`、`tests/unit/test_live_qi_geo_h1_human.py`）のみで、生成 YAML / CSV / 集計 JSON / Markdown は追跡されていない。実データの `experiments/` は作業ツリーに存在しない |
| 13 | GEO-Bench のデータ内容（CC BY-SA 4.0） | `git ls-files \| grep -icE 'geobench.*\.(json\|jsonl\|csv\|parquet)$'` と `configs/geobench-qi-geo.yaml` の目視 | 0 ファイル（データファイルなし。`configs/geobench-qi-geo.yaml` は条件とコメントのみで問題文・記事本文を含まない） | 混入なし。実データはローカル HF キャッシュ（リポジトリ外）と `experiments/` のみ |

5 行目の内訳（GSC の実値ではない）: `benchmarks/live/runner.py` の `first_citation_position` の説明、`documents/live-validation-checklist.md` の本表自身の記載、`src/qigeo/optimizers/qi_geo/ranking.py` の `rank=position + 1`、`tests/unit/test_live_queries.py` の合成フィクスチャ `entry["impressions"] = 467`、`tests/unit/test_live_runner.py` の `first_citation_position` のアサート（3 行）、`third_party/geo_optim/prompts/geval/subjpos_detailed.txt` の上流プロンプト "Subjective Position (1-5)"、`documents/qi-geo-checklist.md` の本記載行。

9 行目の内訳: `benchmarks/live/article.py` の抽出除外規則コメント（おすすめ商品 / CBXランキング）、`docs/live-validation-protocol.md` §2.1・§5 のウィジェット名と版表示（ページ Version：3.6）、`documents/live-validation-checklist.md` §2.1 の版表示と本表自身の記載、`tests/unit/test_live_article.py` の合成 HTML フィクスチャ 4 行、`documents/qi-geo-checklist.md` の本行と本記載行（2 行）。記事本文は含まない。

注記: 件数は追跡 163 ファイルに対して 2026-12-21（issue #34）に再実行した（行 1〜13 の数値はこのときの結果）。`benchmarks/live/page_report.py` の追加後は追跡 166 ファイル（新規 3 ファイル: `benchmarks/live/page_report.py`・`benchmarks/live/citations.py`・`tests/unit/test_page_report.py`）、スキル `.agents/skills/qigeo-goal/SKILL.md` の追加後は 167 ファイル、`Makefile` の追加後は 168 ファイル。新規 3 ファイルについても API キー様文字列 0、`.env`/`experiments/` の追跡 0、第三者の本文なしを確認した。本書は検索パターンと検索例を本文に引用しているため、10 行目の `localhost` のヒットは本書と既存チェックリスト自身の記載である。5・9 行目も本書自身の記載（検索パターンと内訳の引用）を含む（内訳は上記）。いずれも GSC の実値・秘密情報・第三者の本文・実記事本文・レビューシート/盲検シートの内容ではない。

---

## 6. 受け入れコマンド実行結果（2026-12-21、issue #22・#33・#34）

| コマンド | 結果 |
|---|---|
| `uv run ruff check .` | All checks passed! |
| `uv run ruff format --check .` | 108 files already formatted |
| `uv run pytest -q` | 969 passed（unit 952 + integration 17、テストファイル 41 件（unit 39 + integration 2）、5 warnings） |
| `uv run python tools/verify_provenance.py` | OK（exit 0） |
| `uv run python tools/check_docs_consistency.py` | OK: 15 documents checked, 0 violations（exit 0） |
| `uv run python tools/owner_check.py` | 結果: ✅ 22 / ❌ 0 / ⏭ 0（exit 0） |

`third_party/geo_optim/LICENSE` は HEAD とバイト一致（SHA-256 `1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6`、CRLF を保持。`.gitattributes` の `third_party/geo_optim/** -text`）。`LICENSE`（GPL-3.0-or-later）は変更していない。

---

## 7. 関連ドキュメント

- `docs/live-validation-protocol.md`（第 7 版、§6.7 `web_search` 換算表、§9 QI-GEO 接続設計、§10.1・§10.2 完了状況、§11.0 全体サマリ、§11.1〜11.11 実装・H1/H2/H3 記録・レビュー手順・人手判定キット、§12 GEO-Bench QI-GEO 再現）
- `documents/live-validation-checklist.md`（ライブ検証 issue #1〜#7 の完了状況・実測値・混入チェック）
- `documents/plan.md` §9（QI-GEO の位置づけ・評価用クエリの非混入）、§12（Definition of Done）。変更なしで矛盾なし
- `documents/schedule.md` §2.1（QI-GEO 実装フェーズ Q1〜Q6）、§2.2（次期検証フェーズ R1〜R6）、§2.3（恒久対応フェーズ S1〜S5）
- `docs/owner-runbook.md`（オーナー向け 1 枚手引き: オフライン確認、安い順の実測メニュー（GEO-Bench 再現を含む）、人手作業、結果の読み方、トラブル対処）
- `docs/dod-checklist.md`（DoD 15 項目の達成状況。判定は不変で、テスト件数と QI-GEO 実装状況を 2026-12-21 に更新）
- `README.md` §2（検証仮説）、§4.2（Treatment）、§10（非コミット対象）、§12.5（ライブ検証・レビュー・人手判定）、§13（構成・主要ドキュメント）、§14.3・§14.4（差異・制約）
