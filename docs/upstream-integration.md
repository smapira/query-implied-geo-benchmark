# 上流統合ドキュメント（GEO-optim/GEO）

`documents/plan.md` §6（Phase 2）、`docs/implementation-plan.md` §2.5 および T2-4、
`docs/adr/0001-upstream-integration.md` §4 に基づく上流統合の記録である。

| 項目 | 値 |
|---|---|
| 上流リポジトリ URL | https://github.com/GEO-optim/GEO |
| 固定コミット | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` |
| ライセンス | Apache License 2.0（Apache-2.0） |
| 取得日（初回取り込み） | 2026-12-20 |
| ファイル別プロヴェナンス（SHA-256 等） | `third_party/geo_optim/UPSTREAM.md` |
| 帰属表示 | `THIRD_PARTY_NOTICES.md` |
| ライセンス全文 | `third_party/geo_optim/LICENSE` |

---

## 1. `documents/plan.md` §6 の 8 機能に対する判定

判定は `docs/implementation-plan.md` §2.5 を正とする。

| 機能（§6） | 優先度 | 判定 | 理由 | 担当タスク |
|---|---|---|---|---|
| GEO-Bench データセットローダー | P0 | **再実装** | 上流に存在しない（上流は `datasets.load_dataset` を直接呼ぶだけ。audit §6.3） | T4-1 |
| 実験実行基盤 | P0 | **再実装** | `run_geo.py` はライブ検索前提で使えない（上流 Issue #4） | T4-2, T6-1 |
| 未最適化ベースライン | P0 | **再利用（概念）＋再実装** | `run_geo.py:11` の `identity(summary, source) -> summary` の考え方をそのまま使う。呼び出し層は新規 | T5-3 |
| 引用抽出ロジック | P0 | **再利用（vendored）＋改修** | `extract_citations_new` を無改変で保存し、修正版を別に作る | T2-2, T4-3 |
| 引用量・引用位置の評価 | P0 | **再利用（vendored）＋改修** | `impression_word_count_simple` / `impression_pos_count_simple` / `impression_wordpos_count_simple` を無改変で保存。論文準拠版を別に実装 | T2-2, T4-4 |
| 主観評価プロンプト | P1 | **再利用（vendored）** | `geval_prompts/*.txt` 7 ファイルをバイト一致で保存。呼び出し側は再実装 | T2-3, T4-5 |
| 既存 GEO 最適化アルゴリズム | P1 | **再利用（vendored）＋改修** | 9 手法のプロンプトを保存。LLM 呼び出しとフェンス抽出は移植・再実装 | T2-3, T5-4 |
| キャッシュ機構 | P2 | **再実装** | 上流の JSON キャッシュはタプル文字列キーでアンブリック書き込み（audit §9）。旧 SDK のリトライと結合している | T3-3 |

---

## 2. 除外した上流ファイル・ディレクトリ

`docs/implementation-plan.md` §2.4 の 5 項目。いずれも `third_party/` には取り込まない。

| 上流の対象 | 除外理由 | 代替実装先 |
|---|---|---|
| `src/search_try.py` 全体 | Google を直接スクレイプする検索パイプライン。利用規約・再現性・信頼性のすべてで不可で、上流 Issue #5 で破綻済み（audit §12.1）。固定プール評価の要件に反する（ADR §4.1） | 検索パイプラインの代替は持たない（固定プール評価のため検索しない）。回答生成は `benchmarks/evaluators/answer_generator.py`（T4-2）で実装する |
| `src/run_geo.py` 全体 | ライブ検索前提のオーケストレーションで固定プール評価に使えない。上流はデータセットの `sources` を参照しない（上流 Issue #4、audit §6.3） | `benchmarks/runner.py`（T4-9 / E17）。`improve` 相当のループを固定プール用に再実装する |
| `src/global_cache.json` | サンプル 1 件の空キャッシュ。タプル文字列キーの JSON キャッシュでアトミックでない（audit §9） | `src/qigeo/llm/cache.py`（T3-3）で JSONL + SHA-256 キーのキャッシュを新規実装する |
| `GEO-Bench/leaderboard/` | Gradio アプリで評価ロジックを含まない。`leaderboard.jsonl` は上流の結果値であり本リポジトリの評価には使わない（ADR §4.1） | なし（リーダーボード UI はスコープ外）。実験結果は `benchmarks/runner.py`（E17）が `experiments/<run_id>/manifest.json` と `results.jsonl` に保存する |
| `docs/`（紹介サイト） | Nerfies テンプレート（CC BY-SA 4.0）由来で、取り込む理由がない（ADR §4.1） | なし。本リポジトリの説明は `README.md` に別途用意する |

補足: 上流関数単位の除外（`src/utils.py` の `get_answer` / `check_summaries_exist` など）
および再実装対象は `docs/implementation-plan.md` §2.3、ADR 0001 §4.1 を参照。

---

## 3. Vendored ファイル一覧（取得元・ライセンス・変更履歴）

すべてのファイルの取得元 URL は https://github.com/GEO-optim/GEO 、固定コミットは
`c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888`、ライセンスは Apache-2.0、初回取り込み日は
2026-12-20。ファイル別の SHA-256・上流パス・変更履歴の正本は
`third_party/geo_optim/UPSTREAM.md` のマニフェスト表であり、本表は同じ内容を
取得元・ライセンス・変更履歴の観点で一覧化したものである。

変更種別の定義（詳細は `UPSTREAM.md`）:

- `none`: 上流とバイト一致（無改変）
- `imports_adjusted`: 関数本体は無改変、import 行とモジュール docstring のみ調整
- `extracted`: 上流から文字列・テンプレートをそのまま抽出（部分文字列一致）

| ローカルパス | 上流の所在 | 取得元 URL | 固定コミット | ライセンス | 変更種別 | 変更履歴 |
|---|---|---|---|---|---|---|
| `LICENSE` | `LICENSE` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `metrics_objective.py` | `src/utils.py`（6 関数、24-115 行） | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `imports_adjusted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/answer_prompt.txt` | `src/generative_le.py` の `query_prompt`（7-13 行） | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods/authoritative.txt` | `src/geo_functions.py` の `authoritative_optimization_mine` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods/cite_sources.txt` | `src/geo_functions.py` の `citing_credible_sources_mine` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods/easy_to_understand.txt` | `src/geo_functions.py` の `simple_language_mine` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods/fluency_optimization.txt` | `src/geo_functions.py` の `fluent_optimization_gpt` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods/keyword_stuffing.txt` | `src/geo_functions.py` の `seo_optimize_mine2` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods/quotation_addition.txt` | `src/geo_functions.py` の `more_quotes_mine` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods/statistics_addition.txt` | `src/geo_functions.py` の `stats_optimization_mine` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods/technical_terms.txt` | `src/geo_functions.py` の `technical_terms_mine` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods/unique_words.txt` | `src/geo_functions.py` の `unique_words_optimization_gpt` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geo_methods_system_prompt.txt` | `src/geo_functions.py` の `COMMON_SYSTEM_PROMPT` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `extracted` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geval/diversity_detailed.txt` | `geval_prompts/diversity_detailed.txt` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geval/follow_detailed.txt` | `geval_prompts/follow_detailed.txt` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geval/influence_detailed.txt` | `geval_prompts/influence_detailed.txt` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geval/relevance_detailed.txt` | `geval_prompts/relevance_detailed.txt` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geval/subjcount_detailed.txt` | `geval_prompts/subjcount_detailed.txt` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geval/subjpos_detailed.txt` | `geval_prompts/subjpos_detailed.txt` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `prompts/geval/uniqueness_detailed.txt` | `geval_prompts/uniqueness_detailed.txt` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `reference/generative_le.py` | `src/generative_le.py` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `reference/geo_functions.py` | `src/geo_functions.py` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |
| `reference/utils.py` | `src/utils.py` | https://github.com/GEO-optim/GEO | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | Apache-2.0 | `none` | 2026-12-20 初回取り込みのみ（以後の変更なし） |

検証コマンド: `uv run python tools/verify_provenance.py`（全ファイル一致で exit 0、
不一致時はファイル名を出力して exit 1）。
