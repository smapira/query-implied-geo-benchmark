# 実装スケジュール（直列タスク計画）v1.0

| 状態 | **E1〜E21 完了（2026-12-20）**、**QI-GEO 実装（Q1〜Q6、issue #8〜#13・#15・#16）完了（2026-12-21）**、**次期検証（R1〜R6、issue #17〜#22）完了（2026-12-21）**、**オーナー検証恒久対応（S1〜S5、issue #30・#31・#32・#33・#34、トラッキング #35）完了（2026-12-21）**。product manager の Phase 0/1 成果物をレビューし、v0.1 ドラフトを更新。 |
- 参照: `documents/plan.md`, `docs/upstream-audit.md`, `docs/adr/0001-upstream-integration.md`, `docs/implementation-plan.md`, `docs/dod-checklist.md`
- タスク完了ごとに、このファイルの §2 の状態欄を更新する。
- 最終検証（2026-12-21、恒久対応フェーズ S5 完了後）: `uv run ruff check .` / `uv run ruff format --check .`（**105 files already formatted**）/ `uv run pytest -q`（**910 passed**、unit 893 + integration 17、テストファイル 40 件（unit 38 + integration 2））/ `uv run python tools/verify_provenance.py` / `uv run python tools/check_docs_consistency.py`（15 documents, 0 violations）/ `uv run python tools/doctor.py`（✅ 22 / ❌ 0 / ⏭ 0）がすべて成功。DoD 15 項目の判定は `docs/dod-checklist.md`。QI-GEO 実装フェーズ・次期検証・恒久対応フェーズの完了確認は `documents/qi-geo-checklist.md`（当時の件数は #13 時点で 714 passed / 97 files、#22 時点で 817 passed / 101 files、#33 時点で 908 passed / 105 files）。
- Git: 初回コミット `647db06`（2026-12-20）以降 `origin/main` に push 済み。ライブ検証 issue #1〜#6 はコミット `2a4d8b1`〜`bad0d6b`、ライセンスは `99e7c11`（GPL-3.0-or-later）。
- QI-GEO 実装フェーズの設計は `docs/live-validation-protocol.md` §9（接続設計）・§9.6（ガードレール）、原論文は arXiv:2609.27845v1。

## 0. レビュー結果（v0.1 からの変更点）

1. 承認ゲート通過（2026-12-20）。ADR 0001 を Accepted、implementation-plan を Approved に更新済み。
2. 未確定事項は U1〜U11 を推奨値で確定（§4）。U5（WTR / WCP / DR / Mean Gain の定義式）は IF-GEO（Findings of ACL 2026, https://aclanthology.org/2026.findings-acl.1373.pdf）の式(1)(2)(6)(7)(8) に確定し、E16 のブロックを解除。
3. 有料 API 実行の事前承認ゲートは撤廃（ユーザー判断 2026-12-20）。実行前に想定費用を報告に含める（E19）。
4. PM 計画の不足を補った:
   - T2-2 の AST 一致検証のため `third_party/geo_optim/reference/utils.py` を追加（ADR §4.3, implementation-plan §2.1 に反映済み）。
   - `benchmarks/runner.py` の実装タスクが implementation-plan §8 に無かったため E17 として明示（T3-4 マニフェスト・T4-7 費用/時間と統合）。
   - T2-1 の検証は vendored ファイルが揃ってから実行する必要があるため E4 に配置（E2, E3 の後）。
5. PM の BDD タスク 18 件を実装順・依存関係に沿って 21 件（E1〜E21）に再構成。小さすぎるタスク（T5-2+T5-3、T4-3+T4-8、T2-1+T2-4）は統合した。

## 1. 進行ルール

- タスクは **直列**。1 タスクの完了をメインが確認（取り込み + 受け入れ条件）してから次を依頼する。
- 実行は worker サブスレッド（隔離 worktree）。完了後にメインが `merge_worktrees` で取り込む。
- 依頼書には 目的 / 参照すべき計画箇所 / 作業内容 / 成果物パス / 受け入れ条件（コマンド） / 触ってはいけない範囲 を明記する。
- 各タスクの共通完了条件: `uv run ruff check .`、`uv run ruff format --check .`、`uv run pytest -q` が成功。E4 以降は加えて `uv run python tools/verify_provenance.py` が exit 0。
- ドキュメントは日本語。既存の `documents/plan.md`, `docs/*` と矛盾させない。
- 外部への push、GitHub Issue/PR 作成は行わない。`git commit` は行わない（コミット方針は DoD 確認時にユーザーへ確認）。
- 有料 API: 事前承認なし。E19 の実行前に想定費用を報告に含める。API キーはファイルに書かない。
- GEO-Bench のデータ内容（CC BY-SA 4.0）はリポジトリにコミットしない。テストフィクスチャは自作の合成データのみ。`experiments/` は `.gitignore` 対象。

## 2. タスク一覧（直列順）

| # | 状態 | タスク | 対応 Plan タスク | 主な成果物 |
|---|---|---|---|---|
| E1 | 完了 | プロジェクト設定と依存固定 | T3-1 | `pyproject.toml`, `uv.lock`, `.python-version`, `src/qigeo/`, `tests/` |
| E2 | 完了 | 客観指標の無改変取り込み | T2-2 | `third_party/geo_optim/metrics_objective.py`, `reference/utils.py`, `src/qigeo/adapters/upstream_metrics.py` |
| E3 | 完了 | プロンプト資産の取り込み | T2-3 | `third_party/geo_optim/prompts/`（17 ファイル）, `reference/*.py`, `src/qigeo/adapters/upstream_prompts.py` |
| E4 | 完了 | プロヴェナンス固定と上流統合ドキュメント | T2-1 + T2-4 | `LICENSE`, `UPSTREAM.md`, `THIRD_PARTY_NOTICES.md`, `tools/verify_provenance.py`, `docs/upstream-integration.md` |
| E5 | 完了 | LLM クライアントの抽象化 | T3-2 | `src/qigeo/llm/base.py`, `openai_client.py`, `fake.py` |
| E6 | 完了 | LLM キャッシュ | T3-3 | `src/qigeo/llm/cache.py` |
| E7 | 完了 | GEO-Bench データセットローダー | T4-1 | `benchmarks/datasets/geobench.py` |
| E8 | 完了 | 固定プールでの回答生成 | T4-2 | `benchmarks/evaluators/answer_generator.py` |
| E9 | 完了 | 引用抽出と Citation Rate | T4-3 + T4-8 | `benchmarks/evaluators/citation.py`, `benchmarks/metrics/citation_rate.py` |
| E10 | 完了 | 客観指標（論文準拠版） | T4-4 | `benchmarks/metrics/objective.py` |
| E11 | 完了 | 主観指標（G-Eval）の再実装 | T4-5 | `benchmarks/metrics/subjective.py` |
| E12 | 完了 | Optimizer インターフェースとデータリーク防止 | T5-1 | `src/qigeo/optimizers/base.py` |
| E13 | 完了 | レジストリと Identity オプティマイザ | T5-2 + T5-3 | `registry.py`, `identity.py` |
| E14 | 完了 | Original GEO オプティマイザ（9 手法） | T5-4 | `original_geo.py`, `src/qigeo/adapters/code_fence.py` |
| E15 | 完了 | Generic LLM と QI-GEO スタブ | T5-5 | `generic_llm.py`, `qi_geo.py` |
| E16 | 完了 | 派生指標（Mean Gain / WTR / WCP / DR） | T4-6 | `benchmarks/metrics/derived.py` |
| E17 | 完了 | ランナー・マニフェスト・費用/時間記録 | T4-9(新規) + T3-4 + T4-7 | `benchmarks/runner.py`, `src/qigeo/manifest.py`, `configs/` |
| E18 | 完了 | スモークテスト（Fake LLM、費用 0） | T6-1 | `configs/smoke.yaml`, `tests/integration/test_smoke.py` |
| E19 | 完了 | 実 LLM 最小スモーク | T6-2 | 費用見積り（実行前）, `docs/reproduction-protocol.md` |
| E20 | 完了 | 再現性検証 | T6-3 | `docs/reproduction-protocol.md` |
| E21 | 完了 | README・ドキュメント更新と DoD 確認 | T6-4 | `README.md`, DoD チェック |

## 2.1 QI-GEO 実装フェーズ（直列順、issue #8〜#12・#15・#16）

| # | 状態 | タスク | 主な成果物 |
|---|---|---|---|
| Q1 | 完了 | QI-GEO 実装 01〜03: 設定・ブロック抽出・共参照解決・関係抽出 | `src/qigeo/optimizers/qi_geo/`（config, blocks, chunks, coref, relations, diagnostics, optimizer）, `tests/unit/test_qi_geo*.py` |
| Q2 | 完了 | QI-GEO 実装 04〜06: KG 対応付け・1 ホップ拡張・情報ギャップ検出 | `mapping.py`, `expansion.py`, `gaps.py`, `tests/unit/test_qi_geo_graph_stages.py` |
| Q3 | 完了 | QI-GEO 実装 07〜08・ガードレール・診断・パイプライン完成 | `ranking.py`, `edits.py`, `guardrails.py`, `diagnostics.py`, `tests/unit/test_qi_geo_edits.py` |
| Q4 | 完了 | ランナー統合と H1 パイロット評価 | `benchmarks/qi_geo_config.py`, `benchmarks/live/qi_geo_h1.py`, `configs/live-cbx-qi-geo-h1.yaml`, protocol §11（H1 は不支持、単一ブロック・出力上限の不具合を記録） |
| Q4.5 | 完了 | QI-GEO 不具合修正（長文単一行のブロック分割・出力トークン設計）と H1 再評価 | #15。最大 800 字の文境界分割、mention 置換 JSON、04/05 簡潔スキーマ、同数見出しベースライン。再実行でも H1 は不支持（41.2%）、編集採用 0 |
| Q4.6 | 完了 | QI-GEO 編集設計の修正: 追記型局所編集（論文 §IV.E）と段階 03 スキーマ簡潔化 | #16。追記型編集（採用 1・破棄 4、他ブロックはバイト一致）、段階 03 3/3 成功、H1 再実行も不支持（11.8%） |
| Q5 | 完了 | 固定プール H2 パイロット（CBX） | `configs/live-cbx-qi-geo.yaml`, protocol §11.7（2 クエリ評価、pawc は qi_geo 0.9167 / identity 0.8500、費用 0.123608 USD、結論不能） |
| Q6 | 完了 | QI-GEO ドキュメント整備と完了確認 | #13。`documents/qi-geo-checklist.md`, README / protocol 最終化、最終検証 714 passed / 97 files |

- 各 Q タスクの詳細は GitHub issue #8〜#13・#15・#16、全体ゴールは #14。
- 実 API の費用上限: Q4 は 1 USD、Q5 は 1 USD（いずれもトークン単価のみ。`web_search` 追加課金は未算入）。
- QI-GEO 固有の前提: 原論文（arXiv:2609.27845v1）にプロンプト・擬似コード・コードリンクは無いため、段階 01〜08 の実装仕様は本文 §IV.B〜E と `docs/live-validation-protocol.md` §9.2・§9.6 から設計し、相違点を docstring に明記する。

## 2.2 次期検証フェーズ（直列順、issue #17〜#22）

| # | 状態 | タスク | 主な成果物 |
|---|---|---|---|
| R1 | 完了 | web_search 追加課金の確認と pricing 反映 | `configs/pricing.yaml`（$10/1k calls）、`benchmarks/metrics/cost.py`、ランナーの回数・費用記録、protocol §6.7 換算表 |
| R2 | 完了 | H3: 言い換えクエリセットと H1 カバレッジ評価 | `configs/live-cbx-paraphrases.yaml`（17 本）、`qi_geo_h1.py --queries`、protocol §11.8（QI-GEO 2/17 = 11.8%、不支持、費用 0.158048 USD） |
| R3 | 完了 | 固定プール H2 本実験（17 クエリ × 12 optimizer × n=3） | `configs/live-cbx-full-pool.yaml`, protocol §11.9（9 評価クエリ・回答 324 本、pawc identity 0.8304 / qi_geo 0.8000、CI は 0 を含み改善の証拠なし、費用 1.307671 USD） |
| R4 | 完了 | 保護セクション編集提案の人手レビュー運用とツール | `benchmarks/live/qi_geo_review.py`, `tests/unit/test_live_qi_geo_review.py`, protocol §11.10、`append_addition` の改行位置修正 |
| R5 | 完了 | 人手 H1 判定キット（盲検シート生成と κ 集計） | `benchmarks/live/qi_geo_h1_human.py`, `tests/unit/test_live_qi_geo_h1_human.py`, protocol §11.11 |
| R6 | 完了 | 次期検証のドキュメント整備と完了確認 | README §2・§10・§12.5・§13・§14、protocol 第 6 版（§6.7・§10.1・§10.2・§11.0）、`documents/qi-geo-checklist.md`（#17〜#23 の節・費用合計 2.562006 USD・混入チェック）、`documents/schedule.md`、`documents/live-validation-checklist.md`、`docs/dod-checklist.md`（件数のみ更新）。4 コマンド成功（817 passed / 101 files / provenance OK）、混入 0 件 |

- 各 R タスクの詳細は GitHub issue #17〜#22、全体ゴールは #23（R1〜R6 すべて完了。残る未実施は `documents/qi-geo-checklist.md` §4: H1 人手判定の 2 名目・κ の集計（1 名分は実施済み 41.2%）、H2 の独立 2 回目、H3 本格検証・H4、L2、`web_search` 実請求額の確認）。
- 実 API の費用上限: R2 は 1 USD、R3 は 5 USD（トークン単価 + `web_search` 呼び出し課金。R1 の反映後）。
- R4 の出力（レビューキュー・候補文書）と R5 の盲検シートは本文・提案を含むため `experiments/` 配下のみに保存し、コミットしない。
- R3 で QI-GEO のプロンプト・閾値・ガードレールは H1 の結果に合わせて調整しない（事前登録した設計のまま測る）。

## 2.3 オーナー検証恒久対応フェーズ（直列順、issue #31・#32・#33・#30・#34）と継続（#37・#38・#39）

| # | 状態 | タスク（issue） | 主な成果物 |
|---|---|---|---|
| S1 | 完了 | ドキュメント整合チェックの恒久化（#30） | `tools/check_docs_consistency.py`, `tests/unit/test_docs_consistency.py`, 既存の不整合修正 |
| S2 | 完了 | オーナー向けワンストップ検証（#31） | `tools/doctor.py`（オフライン確認。S4 で新設定を追加したため 22 項目）, `docs/owner-runbook.md`, `tests/unit/test_doctor.py` |
| S3 | 完了 | 承認済み編集を H2/H1 計測に反映（#32） | `apply_approved_edits` 共通化、`review_file` キー（`pool_runner.py` / `qi_geo_h1.py`）、manifest の `review` 記録、protocol §11.10.9 |
| S4 | 完了 | GEO-Bench 上での QI-GEO 再現実験（#33） | `configs/geobench-qi-geo.yaml`, `benchmarks/runner.py` の G-Eval 有効化・`subjective.max_items`・`budget_usd`、`benchmarks/metrics/subjective.py` の parse 修正、`docs/reproduction-protocol.md` §8、protocol §12（pilot 0.865 + 本実行 4.163 = 5.028 USD、30 件・n=3。`qi_geo` PAWC +23.3%・主観 +1.27% で **部分的一致・結論不能**） |
| S5 | 完了 | QA と最終整備（#34） | 6 コマンドの完走（910 passed / 105 files / 0 violations / `doctor` 22 項目）、`docs/owner-runbook.md` に GEO-Bench 再現（`--dry-run` / `--limit`、`budget_usd`）を反映、`AGENTS.md` §3.4・§3.5・§5・§7、`documents/qi-geo-checklist.md` に S フェーズの節と費用合計 7.58959575 USD、`README.md` §2・§12.5・§13、混入チェック 163 ファイル・混入 0 件 |

| S6 | 完了 | 計測の穴を塞ぐ（#37） | 引用指標の測り方の整理（固定プールは `citation_rate` 1.0 の天井なので `pawc` で見る／引用は `page_report --live --force-search` と L2 で測る）、`review_file` 再計測は承認 0 件のため実施しない旨、H1 人手判定 1 名の扱い、L2 のクローズ・再構築を protocol §11.12.3 に記録 |
| S7 | 完了 | QI-GEO の弱点を直す（#38） | 段階 05 の（概念, 出所ノード）重複判定、段階 06 複合概念の既出除外、段階 07 アンカー分散選択、段階 08 `安全` 追加・文脈照合・保護時も `claim_check` を実行。H1 再測定 `20261222T135035Z-64eb8a7b`（1/17 = 5.9%、不支持）、H2 再測定 `20261222T135241Z-db44cc5e`（5 評価クエリ、`qi_geo` 0.8230 対 `identity` 0.8353、mean_gain −0.0123、CI [−0.1033, +0.1068]、改善なし）、protocol §11.1.3・§11.12 |
| S8 | 完了 | 検証サイトでの実地検証（L2）への接続（#39）— クローズし再構築 | #26・#39 を not planned でクローズ（候補文書が弱く、QI-GEO の修正後も数値が改善しないため。protocol §11.12.3）。再構築は候補文書が作れる状態になってから |
| S9 | 未完了 | 検証設計の再構築（#40） | 設計案を protocol §13 に置いた（2026-12-22、費用 0 USD）。対象文書は固有のサイトを使わず抽象化で決定済み（§13.3(a)）。ユーザーフィードバックの形式を作成（§13.5、`docs/user-feedback.md`・`configs/user-feedback-template.yaml`・`benchmarks/live/user_feedback.py`）。§13.4 の残りのオーナー判断のあと、確定した事前登録を新しい節に書く。決定・実行は未実施 |
| S10 | 未完了 | QI-GEO の手法・プロンプトの見直し（#41） | 未着手（#40 の結果を見てから着手を決める）。段階 05〜08 の設計の見直し |
| S11 | 未完了 | GEO-Bench QI-GEO 再現の追試（#42） | 未実施。件数 100・反復・独立 judge。費用目安 約 14 USD〜（30 件 4.16297625 USD の単純比例）。上限は実行前に protocol で確定 |
| S12 | 未完了 | 他サービス横断の引用計測（#43） | 未実施（Perplexity・Gemini の API キー・有料契約待ち） |
| S13 | 未完了 | L2 公開後計測の再構築（#44） | 未着手（#40 の新しい検証設計の確定後） |
| S14 | 完了 | H1 の評価候補を段階 05.5 の `intents` に切り替える（#45） | seo からの要求で、H1 の評価候補を従来の上位 5 ギャップから段階 05.5 の `intents` に切り替えることを決定（protocol §13.4 の 9、2026-12-22）。旧い H1 の結果は当時の記録として残し、新しい検証設計（#40）で新しい事前登録として測り直す（実装は #40） |
| S15 | 未完了 | 抽象評価文書の題材と本数（#46） | オーナー判断待ち（protocol §13.4 の 1）。A: 架空の題材 1 本から始める（推奨）／B: 架空の題材 2〜3 本／C: 実在の一般的な話題を題材名だけ伏せて使う（非推奨） |
| S16 | 未完了 | 意図インベントリ（正解データ）の作り方（#47） | オーナー判断待ち（protocol §13.4 の 2）。A: オーナーが書く／B: LLM が下書きしオーナーが承認（推奨）／C: 公開データセットの質問を使う |
| S17 | 未完了 | 判定の人手を何名出すか（#48） | オーナー判断待ち（protocol §13.4 の 3）。A: 人手 2 名で κ／B: 人手 1 名の参考値 + LLM 複数反復（推奨）／C: LLM のみ |
| S18 | 未完了 | H2 の効果測定の規模（#49） | オーナー判断待ち（protocol §13.4 の 4）。A: 検出力のある固定プール（約 56 クエリ・目安 約 4〜6 USD/実行）／B: まず編集収量と人手承認率だけ（0 USD・推奨）。実 GSE は抽象文書では行わない |
| S19 | 未完了 | ユーザー体験の対象と人数（#50） | オーナー判断待ち（protocol §13.4 の 6・§13.5）。A: 外部の利用者 3 名／B: 5〜10 名／C: まずオーナー 1 名のパイロットだけ（推奨） |
| S20 | 未完了 | フィードバックの受け渡しと実行環境（#51） | オーナー判断待ち（protocol §13.4 の 7・§13.5）。A: 利用者が自分の環境で実行し YAML を返す／B: オーナーが代わりに実行して `page_report.md` を共有／C: 両方（推奨） |
| S21 | 未完了 | フィードバックを新しい設計にどう使うか（#52） | オーナー判断待ち（protocol §13.4 の 8・§13.5）。A: 意図インベントリの材料と層ごとの判定の参考にする（推奨）／B: 定性の参考として併記するだけ／C: 使わず公開レポートにだけ使う |
| S22 | 完了 | `page_report.py` に `--max-intents` / `--max-gaps` を追加（#53） | 既定 5 / 5 のまま、段階 05.5 の推定検索意図の上限と段階 06〜07 のギャップ上限を CLI から指定（`parse_qi_geo_section` に 2 キーだけ渡す）。dry-run・`page_manifest.json`・`page_report.md` §1/§3 に実効値・参考値の注記・`intent_truncation` を記録。1 未満は引数エラー（終了コード 2）。テスト 17 件追加（1040 passed） |

- 全体ゴールは #35（S1〜S5 すべて完了）。クローズ: #24（評価者 1 名で実施、7/17 = 41.2%、protocol §11.11.7）、#25（保護セクション実レビューを 1 名で完了）、#26・#39（L2、再構築）、#27（H2 独立 2 回目、実施しない）、#29（実請求額確認、スコープ外）、#28（H3/H4 本格検証、H3 不支持・H4 は測った範囲で不支持。protocol §9.5.4・§11.13、費用 2.216 USD）。オープン: #40（検証設計の再構築、S9）、#41〜#44（S10〜S13: 手法見直し・GEO-Bench 追試・他サービス横断・L2 再構築）、#46〜#52（S15〜S21: §13.4 の残りのオーナー判断。#40 から分割）。
- S6〜S8 は 2026-12-22 に追加した継続タスク。S6（#37）・S7（#38）は完了、S8（#39）はクローズ（再構築）。S7 のあとに実施した #28（H3/H4 本格検証）は S7 の表に含めず protocol §9.5.4・§11.13 に記録した。S9（#40）は検証設計の再構築（設計案は protocol §13、2026-12-22）。S10〜S13（#41〜#44）は 2026-12-22 に起票した未実施項目。S14（#45）は seo からの要求で H1 の評価候補を段階 05.5 の `intents` に切り替えることを決定（2026-12-22、旧結果は当時のまま、実装は #40）。S15〜S21（#46〜#52）は 2026-12-22 にオーナー判断「個別 issue に分けたい」を受けて #40 から分割したオーナー判断（§13.4 の 1・2・3・4・6〜8）。S22（#53）は同日の `page_report` CLI 拡張（`--max-intents` / `--max-gaps`、完了）。
- 実 API を使うのは S4（上限 15 USD、実際の記録費用は pilot + 本実行 = 5.02758975 USD）のみ。S1〜S3・S5 は Fake ・オフライン（費用 0 USD）。
- 優先順位と issue 番号の対応は `AGENTS.md` §3.4・§3.5 と一致させ、`tools/check_docs_consistency.py`（S1）で検査する。

## 3. タスク詳細

各タスクの BDD シナリオは `docs/implementation-plan.md` §8 の対応タスク節を正とする。ここには実装上の注意だけを補足する。

### E1 プロジェクト設定と依存固定（T3-1）
- 内容: `pyproject.toml`（`requires-python = ">=3.12,<3.13"`、`dependencies` / `[dependency-groups] dev`、ruff / pytest 設定。`qigeo` を `src/` レイアウトで import できる build-system 設定を含む）、`.python-version`、`uv.lock`、`src/qigeo/__init__.py`、`benchmarks/__init__.py`（テストから import 可能にする）、`tests/unit/test_smoke.py`、`.gitignore`（`experiments/`, `.env`, `.venv` など）。
- 受け入れ: `uv sync --locked` / `uv run python -c "import qigeo"` / `uv run ruff check .` / `uv run ruff format --check .` / `uv run pytest -q` が成功。
- 注意: 現行の `python3` は 3.15.2 のため uv で 3.12 を導入する。`uv run pytest` で `src/` と `benchmarks/` が import できる設定（`pythonpath` またはパッケージ設定）を入れること。依存の実バージョンは `uv lock` で確定し `uv.lock` に固定する。

### E2 客観指標の無改変取り込み（T2-2）
- 内容: 上流コミット `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` の `src/utils.py` から 6 関数（`get_num_words`, `extract_citations_new`, `impression_wordpos_count_simple`, `impression_word_count_simple`, `impression_pos_count_simple`, `impression_para_based`）を無改変で `third_party/geo_optim/metrics_objective.py` に取り込み、`src/qigeo/adapters/upstream_metrics.py` を用意。`reference/utils.py` は上流ファイルとバイト一致で保存（AST 一致検証用）。
- 受け入れ: implementation-plan T2-2 の 6 シナリオ。上流コミットは `$TMPDIR` にクローンして取得すること（リポジトリ内にクローンを残さない）。
- 注意: docstring に「上流挙動の記録であり正しさの主張ではない」と明記する。`nltk` の `punkt_tab` が必要ならオフラインでもテストできるようデータ取得をテストの前提にしない（無ければ明示エラー）。

### E3 プロンプト資産の取り込み（T2-3）
- 内容: `third_party/geo_optim/prompts/` に answer 1 + geo_methods 9 + geval 7 の 17 ファイル、`third_party/geo_optim/reference/geo_functions.py` と `reference/generative_le.py` をバイト一致で保存、`src/qigeo/adapters/upstream_prompts.py`。
- 受け入れ: implementation-plan T2-3 の 5 シナリオ（抽出ミスがないことの部分文字列照合、geval 7 件の SHA-256 一致を含む）。

### E4 プロヴェナンス固定と上流統合ドキュメント（T2-1 + T2-4）
- 内容: `third_party/geo_optim/LICENSE`（バイト一致）、`UPSTREAM.md`（URL・コミット・取得日・全 vendored ファイルの SHA-256・変更種別）、`THIRD_PARTY_NOTICES.md`、`tools/verify_provenance.py`、`tests/unit/test_provenance.py`、`docs/upstream-integration.md`（8 機能の判定表・除外ファイル表・vendored ファイル表）。
- 受け入れ: implementation-plan T2-1 の 4 シナリオ + T2-4 の 3 条件。`uv run python tools/verify_provenance.py` が exit 0、1 ファイル改変で exit 1。対象には E2/E3 の全 vendored ファイルを含める。

### E5 LLM クライアントの抽象化（T3-2）
- 内容: `LLMClient` Protocol、`OpenAICompatibleClient`（`OPENAI_API_KEY` / `OPENAI_BASE_URL`、タイムアウト、429/5xx/timeout のみ最大 3 回指数バックオフ、4xx は即エラー）、`FakeLLMClient`（プロンプトの SHA-256 から決定論的出力）、`Usage` / `LLMResponse`。
- 受け入れ: implementation-plan T3-2 の 7 シナリオ。ネットワーク不要（モック）。

### E6 LLM キャッシュ（T3-3）
- 内容: JSONL + SHA-256 キー（provider, model, prompt, system, temperature, n, max_tokens）。一時ファイル + rename でアトミック書き込み。壊れた最終行はスキップして警告。既定パス `experiments/.cache/llm_cache.jsonl`（gitignore）。
- 受け入れ: implementation-plan T3-3 の 4 シナリオ。

### E7 GEO-Bench データセットローダー（T4-1）
- 内容: `BenchItem` / `Source`、`load_geobench(split="test", revision="d60a5051…", limit, seed)`、`DatasetUnavailableError`。`datasets` のキャッシュを利用し、ネットワーク不通時はローカルキャッシュを使う。
- 受け入れ: implementation-plan T4-1 の 8 シナリオ。テストはネットワーク禁止でも通ること（合成フィクスチャ + キャッシュ）。実データの取得確認はローカル HF キャッシュ（リポジトリ外）で行い、結果を docs に記録。

### E8 固定プールでの回答生成（T4-2）
- 内容: `build_answer_prompt(item)`（`### Source 1:` 〜）、`generate_answers(item, llm, n=5)`、上流 `generative_le.py` の `query_prompt` を `third_party/geo_optim/prompts/answer_prompt.txt` から使う。検索系ライブラリを import しない。
- 受け入れ: implementation-plan T4-2 の 6 シナリオ。

### E9 引用抽出と Citation Rate（T4-3 + T4-8）
- 内容: `extract_citations(text)`（修正版）と上流互換の参照実装（vendored `extract_citations_new` をラップ）、不正引用番号の `invalid_citations` 記録、`citation_rate(...)`。
- 受け入れ: implementation-plan T4-3 の 8 シナリオ + T4-8 の 6 シナリオ。上流挙動と修正版の差をテストで固定する。

### E10 客観指標（論文準拠版）（T4-4）
- 内容: `benchmarks/metrics/objective.py` に論文式 (2)(3) の `word_count_impression` / `pawc`、`legacy_upstream` モード（vendored 関数を利用）、`pos_index_base` 切替、語数定義切替。
- 受け入れ: implementation-plan T4-4 の 8 シナリオ（audit §7.3 の実測値と一致、上流値との差を明示的に assert）。

### E11 主観指標（G-Eval）の再実装（T4-5）
- 内容: `benchmarks/metrics/subjective.py`。7 観点の G-Eval プロンプト（`third_party/geo_optim/prompts/geval/`）を使い、`score(item, answer, source_index, metric)` を実装。`parse` 方式既定・`logprob` 方式は任意。不正出力は 1 回再試行し、だめなら `None`。キャッシュ利用。既定は無効（`subjective.enabled: false`）。
- 受け入れ: implementation-plan T4-5 の 6 シナリオ（Fake LLM、ネットワーク不要）。

### E12 Optimizer インターフェースとデータリーク防止（T5-1）
- 内容: `src/qigeo/optimizers/base.py` に `Document`, `OptimizationContext`（`query` フィールドを持たない）, `Optimizer` Protocol。
- 受け入れ: implementation-plan T5-1 の 4 シナリオ（`inspect.signature` / `dataclasses.fields` / 呼び出しキャプチャ / プロンプトキャプチャで評価クエリ非混入を検証）。

### E13 レジストリと Identity オプティマイザ（T5-2 + T5-3）
- 内容: `src/qigeo/optimizers/registry.py`（`register_optimizer`, `get_optimizer`, `list_optimizers`）、`identity.py`。
- 受け入れ: implementation-plan T5-2 の 4 シナリオ + T5-3 の 2 シナリオ。`list_optimizers()` の全件一覧テストは E15 完了後に完成する（E13 では `identity` が登録・取得できることを assert する）。

### E14 Original GEO オプティマイザ（9 手法）（T5-4）
- 内容: `src/qigeo/optimizers/original_geo.py`（9 手法、プロンプトは E3 の `geo_methods/*.txt`）、`src/qigeo/adapters/code_fence.py`（上流 `get_summary` の挙動を移植）、レジストリに 9 件登録。
- 受け入れ: implementation-plan T5-4 の 6 シナリオ。

### E15 Generic LLM と QI-GEO スタブ（T5-5）
- 内容: `generic_llm.py`（一般的な LLM 最適化プロンプト）、`qi_geo.py`（`NotImplementedError`、`query` を受け取るメソッドを持たない）。レジストリに登録。（注: QI-GEO 本体は後続の QI-GEO 実装フェーズ #8〜#10・#15・#16 で `src/qigeo/optimizers/qi_geo/` に実装済み）
- 受け入れ: implementation-plan T5-5 の 3 シナリオ + E13 で保留した `list_optimizers()` の完全一覧テスト（`identity` / `original_geo_*` 9 件 / `generic_llm` / `qi_geo`）。

### E16 派生指標（Mean Gain / WTR / WCP / DR）（T4-6）
- 内容: `benchmarks/metrics/derived.py`。定義は IF-GEO（Findings of ACL 2026, https://aclanthology.org/2026.findings-acl.1373.pdf）式(1)(2)(6)(7)(8):
  `Δv_i = v(D', q_i) − v(D, q_i)`、`Mean Gain = (1/m) Σ Δv_i`、`WCP = min_i Δv_i`、`DR = (1/m) Σ min(0, Δv_i)^2`、`WTR = (1/m) Σ I(Δv_i ≥ 0)`。分母 0 は `nan` でなく `None`。
- 受け入れ: implementation-plan T4-6 の 5 シナリオ。docstring に定義の出典と式を明記する。

### E17 ランナー・マニフェスト・費用/時間記録（新規 + T3-4 + T4-7）
- 内容: `benchmarks/runner.py`（設定 YAML: データセット、最適化手法、モデル、温度、n、シード、指標。Phase 6 の手順 1〜8 を実行し、`experiments/<run_id>/manifest.json` と `results.jsonl` を保存）、`src/qigeo/manifest.py`、`configs/default.yaml`、`configs/pricing.yaml`。`execution_cost` / `wall_time_sec` を記録（`FakeLLMClient` は 0.0、単価未登録モデルは `None` + 警告）。
- 受け入れ: implementation-plan T3-4 の 4 シナリオ + T4-7 の 3 シナリオ + 合成フィクスチャ + Fake LLM で 1 クエリを端から端まで実行し `manifest.json` / `results.jsonl` が生成される結合テスト。ネットワーク不要。

### E18 スモークテスト（Fake LLM、費用 0）（T6-1）
- 内容: `configs/smoke.yaml`（1 クエリ、5 文書、identity + original_geo 1 手法、Fake LLM）、`tests/integration/test_smoke.py`。
- 受け入れ: implementation-plan T6-1 の 4 シナリオ。`uv run python benchmarks/runner.py --config configs/smoke.yaml` が exit 0、ネットワークアクセス 0、手順 1〜8 のレコードが揃い、2 回実行で `results.jsonl` が一致（`run_id`・時刻を除く）。

### E19 実 LLM 最小スモーク（T6-2）
- 内容: 1 クエリ・5 文書・identity + 1 手法・回答 5 本を実 LLM で実行。実行前にモデル・単価・トークン数から想定費用を算出して報告に含める（事前承認待ちはしない）。API キーが無い場合は実行せず、ブロック理由を報告。結果は `experiments/` に保存し、`docs/reproduction-protocol.md` の初版を作成。
- 受け入れ: 費用見積りが報告に含まれ、実行した場合は `manifest.json` に実費用が記録されている。実行結果は gitignore された `experiments/` のみに置く。

### E20 再現性検証（T6-3）
- 内容: manifest（モデル、温度、シード、データセット revision、上流コミット）からの再実行手順を `docs/reproduction-protocol.md` に確定。Fake LLM は完全一致、実 LLM（temperature > 0）は不一致を記録し分散の程度を報告。
- 受け入れ: implementation-plan T6-3 の条件。

### E21 README・ドキュメント更新と DoD 確認（T6-4）
- 内容: `README.md` にセットアップと実行方法、原論文・上流実装との差異の明文化。`docs/upstream-integration.md` / `docs/reproduction-protocol.md` の最終化。`documents/plan.md` §12 の DoD を根拠付きでチェック。
- 受け入れ: DoD 全項目に根拠が示され、未達項目は理由と残タスクを明記。

## 4. 決定事項（2026-12-20 承認済み）

| # | 決定 |
|---|---|
| U1 | ExtendedGEOBench は使わない（公開が確認できない） |
| U2 | `pos(s)` は 0 始まりを既定とし、設定で 1 始まりに切替可能 |
| U3 | データセットは研究目的のローカル利用のみ（再配布しない） |
| U4 | リポジトリ全体は社内専有のまま。`third_party/` のみ Apache-2.0 |
| U5 | 派生指標は IF-GEO（Findings of ACL 2026）式(1)(2)(6)(7)(8) に従う（§0 参照） |
| U6 | 評価用 LLM は E19 の実行時に設定ファイルで選定し、manifest に記録する |
| U7 | API 予算上限は設けない。E19 で実行前に想定費用を報告する |
| U8 | `documents/` と `docs/` は両方残す |
| U9 | 主観指標は既定で無効（`subjective.enabled: false`） |
| U10 | データセットの内容はリポジトリにコミットしない。テストフィクスチャは自作 |
| U11 | Mention Rate / Factual Accuracy / Semantic Preservation は今回のスコープ外として README に注記 |

## 5. Definition of Done 対応表

| DoD 項目（`documents/plan.md` §12） | 担当 |
|---|---|
| 上流リポジトリのソースコード調査が完了している | Phase 0 完了（`docs/upstream-audit.md`） |
| 取り込み方式と採用理由が記録されている | Phase 1 完了（`docs/adr/0001-upstream-integration.md`） |
| 上流のコミットハッシュが固定されている | E4 |
| ライセンスと著作権表示が維持されている | E4 |
| 依存関係が固定されている | E1 |
| GEO-Bench を読み込める | E7 |
| 未最適化ベースラインを実行できる | E13, E17, E18 |
| 既存 GEO 手法を実行できる | E14, E18 |
| 引用率および評価指標を算出できる | E9, E10, E16 |
| 独自アルゴリズムを追加できる | E12, E13, E15 |
| 評価用クエリのデータリークを防止できる | E12 |
| 単体テストが通過している | E1〜E20 |
| 実験条件と結果を保存できる | E17, E18 |
| README にセットアップと実行方法が記載されている | E21 |
| 原論文・上流実装との差異が明文化されている | E4, E10, E21 |
