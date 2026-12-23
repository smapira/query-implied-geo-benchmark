# CLI ガイド（各コマンドの入力と出力）

このリポジトリのコマンドが「何を受け取り、何を出し、どこに保存するか」を 1 枚にまとめる。実行はすべてリポジトリルートで行う。手順・判定基準・実測記録は [owner-runbook.md](owner-runbook.md)、[live-validation-protocol.md](live-validation-protocol.md)、[reproduction-protocol.md](reproduction-protocol.md) を参照。

## 共通の約束

- **API キー**: `OPENAI_API_KEY` を環境変数で渡す。ランナーは `.env` を自動読み込みしない。`set -a; . ./.env; set +a` などで export するか、`make` の target を使う（`Makefile` は `.env` の `OPENAI_API_KEY` だけを読んで渡す。値は表示しない）。キーは文書・結果・ログに書かない。
- **出力先**: すべて `experiments/<run_id>/`（`.gitignore` 対象、コミットしない）。`run_id` は `<UTC の YYYYMMDDTHHMMSSZ>-<8 桁 hex>`。回答本文・ページ本文・最適化文書・診断はここにだけ保存する（回答本文は文字数と SHA-256 のみ記録することが多い）。
- **費用**: `configs/pricing.yaml` の単価による**記録額（USD）**で、実請求額ではない（単価は要確認）。`web_search` は `web_search_per_1000_calls_usd: 10.00`（1,000 呼び出し $10）。`budget_usd` を超えた時点で中止し、`manifest.json` に `error` と部分的な usage / 費用を残す。
- **`--dry-run`**: 設定・引数の検証と計画の表示だけ。API は呼ばず、ファイルも作らない（`page_report.py` はページ取得もしない）。
- **終了コード**: 0 = 成功、1 = エラー（エラー内容は stderr、可能なものは `manifest.json` の `error` にも記録）。引数そのものを argparse が拒否したとき（`--url` なし、数値でない `--repetitions abc`、`--max-intents 0`・`--max-gaps 0`）は usage とエラーを stderr に出して**終了コード 2**。`--max-queries`・`--repetitions`・`--budget-usd` などの範囲検証は `PageReportConfig` が行うので従来どおり終了コード 1（既存の挙動）。成功時の標準出力の末尾に `run_id=... manifest=... results=... report=...` の形で出力先を出す。
- **失敗時**: `manifest.json`（または `page_manifest.json` / `live_manifest.json`）に `error` が入り、途中までの `results.jsonl` は残る。

## コマンド一覧

| コマンド | 何をするか | 入力 | 主な出力（`experiments/<run_id>/`） | 費用目安（上限） | make |
|---|---|---|---|---|---|
| `tools/doctor.py` | 環境・設定・`experiments/`・機構の診断 | 引数だけ（`--online` 時は `OPENAI_API_KEY`） | なし（標準出力のみ。`--online` の smoke は `experiments/` へ） | 0（`--online` 約 $0.03、上限 0.1） | `make doctor` / `make doctor-online` |
| `tools/verify_provenance.py` | 取り込み済み上流ファイルの SHA-256 照合 | なし | なし（標準出力） | 0 | `make verify` の 1 つ |
| `tools/check_docs_consistency.py` | ドキュメントのリンク・パス・節参照・ issue 一覧の整合 | なし | なし（標準出力） | 0 | `make verify` の 1 つ |
| `benchmarks/runner.py` | GEO-Bench パイプライン（客観指標・主観 G-Eval 任意） | config YAML | `manifest.json`, `results.jsonl`, `qi_geo/` | 設定次第（`configs/geobench-qi-geo.yaml` は 30 件で約 $5、上限 15） | `make geobench-dry` / `geobench-pilot` / `geobench` |
| `benchmarks/live/runner.py` | 実生成AI検索での引用計測（CBX ベースライン） | config YAML + クエリ YAML | `live_manifest.json`, `live_results.jsonl`, `report.md` | 17 クエリ 1 反復で約 $0.35（トークン 0.116 + web_search 23 回 0.23 = 記録 0.346 USD） | — |
| `benchmarks/live/pool_runner.py` | 固定候補プールでの GEO 比較（H2） | config YAML + クエリ YAML（任意で `review_file`） | `manifest.json`, `results.jsonl`, `report.md`, `optimized_documents/`, `qi_geo/` | パイロット約 $0.12（上限 1）、本実験約 $1.31（上限 5） | `make h2` / `make h2-full` |
| `benchmarks/live/qi_geo_h1.py` | H1（クエリなしの意図推定）の評価 | config YAML + `--queries`（任意） | `manifest.json`, `results.jsonl`, `report.md`, `optimized_document.txt`, `qi_geo/` | 約 $0.16〜0.25（上限 1） | `make h1` |
| `benchmarks/live/qi_geo_review.py` | 保護セクション編集案のレビューキュー出力・適用 | `--run-id` | `qi_geo_review.yaml`, `cbx_candidate_<run_id>.txt` | 0（LLM なし） | `make review-export` / `review-apply` |
| `benchmarks/live/qi_geo_h1_human.py` | H1 の人手判定シート出力・κ 集計 | `--run-id`, `--reviewer` | `qi_geo_h1_human_r<reviewer>.csv`, `qi_geo_h1_human_candidates.md`, `qi_geo_h1_human_score.json`, `qi_geo_h1_human_report.md` | 0（LLM なし） | `make h1-human-export` / `make h1-human-score` |
| `benchmarks/live/page_report.py` | 任意 URL のページ評価（QI-GEO 推定意図・引用状況・改善提案） | `--url` + 任意のクエリ | `page_manifest.json`, `page_results.jsonl`, `page_report.md`, `optimized_document.txt`, `qi_geo/` | ページ次第。例: 記事ページ `--live --optimize` 約 $0.13、トップページ 約 $0.05（上限 0.5） | `make page` / `page-live` / `page-full` |
| `benchmarks/live/user_feedback.py` | ユーザーフィードバックシートの形式検査・集計（#40） | YAML シート（`configs/user-feedback-template.yaml` をコピーして記入） | `--output <path>` で Markdown 集計（既定は標準出力） | 0（LLM なし） | — |

## 1. `tools/doctor.py`（環境・機構の診断）

- **入力**: 引数のみ。`--json`（機械可読）、`--skip-tests`（`pytest -q` を省く）、`--online`（実 LLM 最小スモークを 1 回実行）、`--root <path>`。`--online` のときだけ環境変数 `OPENAI_API_KEY` を読む（無ければ実 API を呼ばずに ❌ とヒント）。
- **処理**: `[1/4]` 環境（`uv`・Python・`ruff`・`pytest`・`verify_provenance`・`check_docs_consistency`）、`[2/4]` 主要設定 9 本の `--dry-run` と `pricing.yaml`・クエリ一覧の読み込み、`[3/4]` `experiments/` の既存 run 一覧、`[4/4]` 一時ディレクトリでのオフライン演習（レビューの export→approve→apply、H1 人手判定の export→score、Fake LLM スモーク）。`--online` で `[5/5]` オンライン確認（`configs/real-smoke.yaml` を 1 回）が加わる。
- **出力**: 標準出力に ✅/❌/⏭ と詳細・ヒント、末尾に `結果: ✅ N / ❌ N / ⏭ N` と「次にやること」「オーナーの次の一歩」。`--json` では `checks`・`experiments`・`next_steps`・`next_step_menu`（`--online` 時は `online` も）。**ファイルは書かない**（`--online` の smoke だけは通常の `experiments/<run_id>/` に `manifest.json` と `results.jsonl` を書く）。
- **終了コード**: 0 = すべて ✅（⏭ は可）、1 = ❌ あり。

## 2. `benchmarks/runner.py`（GEO-Bench パイプライン）

- **入力**: `--config <yaml>`（既定 `configs/default.yaml`）、`--limit N`（`dataset.limit` の上書き）、`--experiments-dir <dir>`、`--dry-run`。設定のトップレベルキー: `dataset`（`split`・`revision`・`limit`・`seed`）・`llm`・`model`・`temperature`・`n`・`max_tokens`・`optimizers`・`qi_geo`・`metrics`・`subjective`（`enabled`・`scoring`・`max_items`）・`cache`・`pricing_path`・`experiments_dir`・`budget_usd`。
- **出力**: `manifest.json`（条件・費用・`error`）、`results.jsonl`（1 行 1 JSON。レコード種別は `dataset`・`baseline_answers`・`optimized_document`・`optimized_answers`・`evaluation`・`comparison`・`citations`・`derived_metrics`・`subjective_baseline`・`subjective`・`summary`）、QI-GEO 実行時は `qi_geo/<sanitized source_id>.json`（段階 01〜08 の診断）。
- **主な設定ファイル**: `configs/smoke.yaml`（Fake LLM・費用 0）、`configs/real-smoke.yaml`（実 LLM 最小スモーク、`budget_usd: 0.1`）、`configs/geobench-qi-geo.yaml`（GEO-Bench 上での QI-GEO 再現、`limit: 30`・`n: 3`・`subjective.max_items: 5`・`budget_usd: 15.0`）。

## 3. `benchmarks/live/runner.py`（実生成AI検索での引用計測）

- **入力**: `--config <yaml>`（既定 `configs/live-cbx.yaml`）、`--dry-run`。設定: `model`・`queries_path`・`repetitions`・`timeout_sec`・`max_attempts`・`experiments_dir`・`pricing_path`・`llm.provider`（`openai_web_search`）。クエリ YAML（`configs/live-cbx-queries.yaml`）は `target_url`・`target_site`・`queries`（各 `query`・`source`・`note`）。
- **出力**: `live_manifest.json`、`live_results.jsonl`（1 クエリ × 1 反復ごとに 1 レコード: `query`・`source`・`repetition`・`answer_chars`・`answer_sha256`・`citations`・`target_cited`・`site_cited`・`cited_share`・`first_citation_position`・`search_queries`・`web_search_calls`・`web_search_calls_source`・`usage`・`cost_usd` など。回答本文は保存しない）、`report.md`（対象ページ引用率・サイト引用率・引用シェア・引用元ドメイン・クエリ別結果）。

## 4. `benchmarks/live/pool_runner.py`（固定候補プールの比較・H2）

- **入力**: `--config <yaml>`（パイロット `configs/live-cbx-qi-geo.yaml`、本実験 `configs/live-cbx-full-pool.yaml`、H3 の言い換え版 `configs/live-cbx-paraphrases-expanded-h2.yaml`）、`--dry-run`。設定: `model`・`temperature`・`n`・`max_tokens`・`queries_path`・`queries`（サブセット指定）・`optimizers`・`qi_geo`・`pool`・`llm`・`web_search`・`cache`・`pricing_path`・`experiments_dir`・`budget_usd`・任意の `review_file`（承認済みの保護セクション編集を適用してから計測）。
- **出力**: `manifest.json`（プール・条件・`review`・`cost_usd`・`error`）、`results.jsonl`（`target_article`・`pool`・`result`・`derived_metrics`・`optimized_document`・`summary`）、`report.md`（optimizer 別の `pawc` / `word_count_impression` / `citation_rate`、派生指標、クエリ別結果）、`optimized_documents/<optimizer>.txt`、`qi_geo/<sanitized>.json`。

## 5. `benchmarks/live/qi_geo_h1.py`（H1 の評価）

- **入力**: `--config <yaml>`（既定 `configs/live-cbx-qi-geo-h1.yaml`。H3 の拡張言い換え 68 本は `configs/live-cbx-qi-geo-h1-expanded.yaml`、H4(a) の CBD ページは `configs/live-cbd-qi-geo-h1.yaml`）、`--queries <yaml>`（既定は 17 本の主クエリ。H3 の言い換えは `configs/live-cbx-paraphrases.yaml`、拡張セットは `configs/live-cbx-paraphrases-expanded.yaml`、CBD ページは `configs/live-cbd-queries.yaml`）、`--dry-run`。設定に任意で `review_file`。
- **出力**: `manifest.json`、`results.jsonl`（`target_article`・`optimizer`・`coverage`・`validity`・`summary` レコード）、`report.md`（QI-GEO 推定集合・見出し全件・見出し同数・妥当性のカバレッジと事前登録基準の当てはめ）、`optimized_document.txt`、`qi_geo/`。

## 6. `benchmarks/live/qi_geo_review.py`（保護セクション編集のレビュー）

- `export --run-id <id>`: 入力は `experiments/<id>/qi_geo/` の診断（保護セクションで自動採用されなかった編集案）。出力は `experiments/<id>/qi_geo_review.yaml`（各項目に `id`・`anchor_id`・`concept`・`addition`・`decision: pending` など）。人が `decision` を `approve` / `reject` に書き換える。
- `apply --run-id <id>`: 入力は上の YAML と元の文書。出力は `experiments/<id>/cbx_candidate_<id>.txt`（`approve` の追記だけを連結。ガードレール再検査、`source_id`・アンカー・ハッシュの照合。構造の不一致・同一アンカーの二重適用は中止）。
- 共通オプション: `--diagnostics <path>`（`--run-id` の代わりに診断ファイル/ディレクトリを直接指定）、`--experiments-dir`、`--dry-run`、`--force`（`experiments/` 外への書き出しを許可）、`--output <path>`。**LLM は呼ばない（費用 0）**。

## 7. `benchmarks/live/qi_geo_h1_human.py`（H1 の人手判定）

- `export --run-id <id> --reviewer <1|2>`: 入力は `qi_geo/` の上位 5 ギャップとクエリ一覧（`--queries`、既定 `configs/live-cbx-queries.yaml`）。出力は `qi_geo_h1_human_r<reviewer>.csv`（列 `query_id`・`query`・`covered`・`matched_gap_index`・`note`、後ろ 3 列が空欄）と `qi_geo_h1_human_candidates.md`（ルーブリックと候補一覧）。シートにはクエリの出所・条件名・LLM 判定・仮説を含めず、行は `--seed`（既定 0）の固定シャッフル。
- `score --run-id <id>`: 入力は 2 名分の CSV（既定 `qi_geo_h1_human_r1.csv` / `r2.csv`、`--reviewer1-file` / `--reviewer2-file` で上書き可）。出力は `qi_geo_h1_human_score.json` と `qi_geo_h1_human_report.md`（評価者別カバレッジ、一致率、**Cohen's κ**、不一致項目、事前登録基準 ≥50% への当てはめ）。`--llm-judgments <path>` で LLM 判定との比較も可能。欠損・不正値・重複 ID・2 名の ID 集合不一致はファイルを書かずエラー停止。
- 共通オプション: `--diagnostics <path>`（export）、`--dry-run`、`--force`、`--experiments-dir`。**LLM は呼ばない（費用 0）**。

## 8. `benchmarks/live/page_report.py`（任意 URL の汎用ページ評価）

- **入力**: `--url <URL>`（必須。http/https）。`--live`（生成AI検索で引用状況を測る）、`--optimize`（QI-GEO 段階 01〜08 で情報ギャップと追記案を出す）、`--query <text>`（複数可）・`--queries <path>`（YAML の `queries` リスト／`{query, note}` リスト／1 行 1 クエリのテキスト。既存の `configs/live-cbx-queries.yaml` 形式も `target_url` 等を無視して読める）、`--heading-baseline`（見出し・FAQ 由来のクエリを参考値として追加）、`--model`（既定 `gpt-5.4-mini`）、`--repetitions`（既定 1）、`--max-queries`（既定 10）、`--max-intents`（既定 5、1 未満は終了コード 2）、`--max-gaps`（既定 5、1 未満は終了コード 2）、`--force-search`（`web_search` の実行をモデルに任せず指定する。`--live` が必要）、`--budget-usd`（既定 0.5）、`--experiments-dir`（既定 `experiments`）、`--dry-run`。
- **クエリの出所**: `--query` / `--queries` があればそれを使用（QI-GEO は `--optimize` のときだけ実行）。無ければ `--live` の既定として **QI-GEO が推定した検索意図**（段階 05.5 の `intents` が持つ文書の語を使った短い `query`）を使う。旧形式の診断（`intents` 無し）は上位ギャップ概念にフォールバックする。`--heading-baseline` は明示時のみ「見出し由来（参考値）」として追加。
- **出力**: `page_manifest.json`（`run_id`・`url`・`normalized_url`・`target_host`・`model`・`flags`・`qi_geo_mode`・`queries`・`max_queries`・`max_intents`・`max_gaps`・`intent_truncation`・`page`・`qi_geo`（`intents`・`intents_count`・`gaps_count`・`estimated_intents`・`max_intents`・`max_gaps` など）・`usage_total`・`web_search_calls`・`cost_usd`・`error` など）、`page_results.jsonl`（`page`・`qi_geo`（`intents`・`gaps`・`max_intents`・`max_gaps` など）・`citation` レコード）、`page_report.md`（6 節: ①ページ基本情報 ②QI-GEO が推定した検索意図（意図・検索クエリ・根拠・アンカー・信頼度） ③引用状況 ④推定された不足（情報ギャップ） ⑤追記案（`--optimize` のみ、提案であり判定は任意） ⑥費用と限界）。`--optimize` 時は `optimized_document.txt`、QI-GEO 実行時は `qi_geo/<sanitized>.json` も書く。
- **`--force-search`**（`--live` と併用）: 回答モデルの判断に任せず、`web_search` ツールを指定して検索させる（Responses API の `tool_choice: {"type": "web_search"}`）。既定では付けない（既存の計測値・CBX ベースラインを変えないため）。`make` からは `make page-live URL=... EXTRA="--force-search"`。
- **引用状況の読み方**: 回答モデルが `web_search` を呼ばなかった回答（`web_search_calls: 0`）は引用の有無を判定できないため、引用率の分母から除外して「—（判定不能）」と表示し、注記を付ける（issue #36）。レポートの「web_search を実行した回答」が検索が実行された件数。`--force-search` を付けたときは、その旨をレポートに注記する。
- **`--max-intents` / `--max-gaps`**（issue #53）: 段階 05.5 の推定検索意図の上限（既定 5）と段階 06〜07 のギャップ上限（既定 5。段階 06 の検出プロンプトと段階 07 のランキングの両方に効く）。`parse_qi_geo_section({"max_intents": ..., "max_gaps": ...})` で optimizer に渡す（他の QI-GEO キーは共有既定のまま）。**既定値は 5 / 5 のままで、既存の挙動と事前登録の評価を変えない**。既定以外の値で実行すると、dry-run の行・`page_manifest.json`（`max_intents`・`max_gaps`・`config`・`qi_geo`）・`page_report.md`（§1 の行と「既定値以外の上限で実行」の注記。QI-GEO を実行しない `--live --query ...` では注記を出さない）に実効値が入り、事前登録の H1/H2 評価候補（上位 5 ギャップ、protocol §9.5.1）とは別の**参考値**であると明記される。差し替わるのは段階 05.5・06 のプロンプトの上限の数値（`Return at most N search intents.` / `Return at most N gaps.`）だけで、プロンプトの構成・既定の閾値・ガードレール・`max_tokens_per_call`（1024）は変えていない（上限を増やすと応答が `max_tokens_per_call` で切れることがある）。`--max-intents` が `--max-queries` より大きいときは `--live` のクエリが `--max-queries` で頭打ちになり、変換しなかった意図の件数を `page_manifest.json` の `intent_truncation`（`max_intents`・`max_queries`・`intents_count`・`qi_geo_queries`・`not_converted`。1 件以上変換しなかったときだけ記録）と `page_report.md` §3 に記録する。段階 05.5 が意図を 0 件返したときは、`--max-intents` を増やしても従来どおりギャップへフォールバックせず 0 本（§2 に「(検出なし)」の注記）。
- **ページ取得のみ（`--live` も `--optimize` も付けない）**: ページを取得して基本情報と見出しを出すだけ。API は呼ばない（費用 0）。

## 9. `tools/verify_provenance.py` / `tools/check_docs_consistency.py`

- `verify_provenance.py`: `third_party/geo_optim/UPSTREAM.md` の SHA-256 と取り込みファイルを照合する（`--root`・`--manifest` で対象を変更可）。標準出力に `OK: vendored files under ... match ...` か不一致一覧。exit 0/1。
- `check_docs_consistency.py`: `AGENTS.md`・`README.md`・`documents/*.md`・`docs/**/*.md` の相対リンク、バッククォートのリポジトリパス、`docs/live-validation-protocol.md` の `§` 参照、`AGENTS.md` §3.4/§3.5 と `documents/schedule.md` §2.2/§2.3 の issue 一覧を検査する。標準出力に `OK: 15 documents checked ..., 0 violations` か `FAIL: 種類: ファイル:行: 内容`。exit 0/1。

## 10. 出力ファイルの共通の見方

- **`manifest.json`**（`page_manifest.json`・`live_manifest.json` も同様）: `started_at` / `finished_at` / `git_sha` / `dirty` / `python_version` / `uv_lock_sha256` / `model` / 条件（`flags`・`optimizers` など） / `usage_total` / `cost_usd` / `error`。**`error` が入っていれば失敗**（部分結果は残る）。
- **`results.jsonl`**: 1 行 1 JSON で、書き込みごとに flush される（落ちても途中まで読める）。`type` フィールドで種類を見分ける。
- **`report.md`**（`page_report.md` など）: 人間向けの要約。表の見出しと、数値の定義は各ドキュメント（`docs/live-validation-protocol.md` §10・`docs/reproduction-protocol.md`）に合わせている。

## 11. `benchmarks/live/user_feedback.py`（ユーザーフィードバック）

- `validate <yaml>...`: 記入シートを schema version 1 で検査し、`OK: <path>` を出す。違反があれば `error:` を stderr に出して終了コード 1。
- `summarize <yaml>... [--output <path>]`: 複数シートを Markdown に集計する（全体の印象、§2 推定検索意図・§4 不足・§5 追記案の件数、approve 率と理由、`missed_intents`・`actual_queries`、自由記述、読み方と限界）。`--output` を付けるとファイルに書く。
- **入力**: `configs/user-feedback-template.yaml` をコピーして記入した YAML（`experiments/user_feedback/<feedback_id>.yaml`、非コミット）。形式・項目・選択肢・記入ルールは `docs/user-feedback.md`、記入例は `configs/user-feedback-example.yaml`。
- **LLM なし・費用 0・ネットワーク不要**。個人情報と公開したくない URL はシートに書かない（`docs/user-feedback.md`）。

## 12. よく使う組み合わせ

| 目的 | 順番 | 費用目安 |
|---|---|---|
| 環境の確認 | `make doctor` → `make doctor-online` | 0 → 約 $0.03 |
| 任意ページの評価 | `make page URL=...`（無料・ページ取得のみ）→ `make page-full URL=...`（QI-GEO 推定意図 + 引用状況 + 改善提案） | 0 → 約 $0.05〜0.3 |
| H1 | `make h1`（LLM 判定）→ `make h1-human-export RUN_ID=... REVIEWER=1` と `2` → 2 名が記入 → `make h1-human-score RUN_ID=...` | 約 $0.16 + 0 |
| H2 | `make h2`（パイロット）→ `make h2-full`（本実験） | 約 $0.12 → 約 $1.31 |
| GEO-Bench 再現 | `make geobench-dry` → `make geobench-pilot` → `make geobench` | 0 → 約 $0.86 → 約 $4.16（上限 15） |
| 保護セクションのレビュー | `make review-export RUN_ID=...` → 人が `decision: approve/reject` → `make review-apply RUN_ID=...` → `review_file` を設定して H2/H1 を再計測 | 0（再計測は H2 と同じ） |

詳細な手順・判定基準・結果の読み方は [owner-runbook.md](owner-runbook.md)（オフライン確認・実測メニュー・人手作業・トラブル対処）を見る。
