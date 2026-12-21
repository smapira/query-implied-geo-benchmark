# ライブ検証チェックリスト（issue #1〜#7）

| 項目 | 値 |
|---|---|
| 対象 | 自社サイト CBX ページでのライブ検証（issue #1〜#6、トラッキング #7） |
| 確認日 | 2026-12-20（QI-GEO 実装フェーズ・次期検証の状況は 2026-12-21 時点。`documents/qi-geo-checklist.md`） |
| 対象ページ | https://www.thch-vape.shop/guide/substance/cbx（物質辞典 CBX ページ） |
| 設計・手順・結果 | `docs/live-validation-protocol.md`（第 6 版、live 1/6〜6/6＋QI-GEO #8〜#16＋次期検証 #17〜#22 完了） |
| 既存計画 | `documents/plan.md`（§9 QI-GEO、§12 Definition of Done）、`documents/schedule.md` |
| 判定結果 | #1〜#6 はすべて完了。#7（全体ゴール）はタスク #1〜#6、QI-GEO 実装・H1/H2 検証（#8〜#16）、次期検証（#17〜#22: H3 パイロット、固定プール本実験、保護セクションのレビュー運用、人手判定キット）が完了。残るのは人手 2 名の H1 判定の実施・回収、H2 の独立 2 回目、H3 本格検証・H4、L2、`web_search` 実請求額の確認（§4、`documents/qi-geo-checklist.md` §4） |
| リポジトリ公開設定 | public（`smapira/query-implied-geo-benchmark`） |

---

## 1. 判定方法

- 判定は **完了 / 一部 / 未実施** の 3 段階とする。
- 根拠は、実際のファイル・テスト名・実行記録（`run_id`）・受け入れコマンドの結果で示す。
- 実測値は `docs/live-validation-protocol.md` §6・§7 の記載と照合した。
- 検証コマンド（2026-12-20、issue #6 実行。現在の件数は issue #34 時点で `uv run ruff format --check .` 105 files、`uv run pytest -q` 910 passed（unit 893 + integration 17）、`documents/qi-geo-checklist.md` §6）:
  - `uv run ruff check .` → All checks passed!
  - `uv run ruff format --check .` → 74 files already formatted
  - `uv run pytest -q` → **463 passed**（`tests/unit/` 450 件 + `tests/integration/` 13 件）
  - `uv run python tools/verify_provenance.py` → `OK: vendored files under ... match ...`（exit 0）
- `experiments/<run_id>/` と `.env` は `.gitignore` 対象で、リポジトリには含まれない（本チェックリストを書いた作業ツリーにも存在しない）。

---

## 2. issue 別の完了状況

| issue | 内容 | 判定 | 主な成果物 | 主な根拠・数値 |
|---|---|---|---|---|
| #1 | 対象データの取り込みと検証設計 | 完了 | `benchmarks/live/article.py`, `benchmarks/live/queries.py`, `configs/live-cbx-queries.yaml`, `docs/live-validation-protocol.md`（第 1 版） | 抽出本文 20,181 文字・SHA-256 `0b1f3041…`、クエリ 17 本（gsc 14 / article 3） |
| #2 | OpenAI `web_search` クライアント | 完了 | `src/qigeo/llm/web_search.py`, `src/qigeo/urls.py`, `tests/unit/test_web_search_client.py` | `WebCitation` / `WebSearchAnswer` / `OpenAIWebSearchClient`、リトライと URL 正規化のユニットテスト |
| #3 | ライブ引用計測ランナーとベースライン計測 | 完了 | `benchmarks/live/runner.py`, `configs/live-cbx.yaml`, `tests/unit/test_live_runner.py`, protocol §6 | 対象ページ引用 0/17、サイト引用 0/17、費用 0.116060 USD（run `20261220T172627Z-eafbc856`） |
| #4 | CBX 記事での固定プール GEO 比較 | 完了 | `benchmarks/live/pool.py`, `pool_runner.py`, `_common.py`, `configs/live-cbx-pool.yaml`, `tests/unit/test_live_pool.py`, protocol §7 | 2 クエリ評価 × 5 optimizer × n=3、`pawc` は identity 0.8972 が最大で結論不能、費用 0.169957 USD（run `20261220T180505Z-2bbed3db`） |
| #5 | 公開後の効果測定手順と QI-GEO 接続設計 | 完了 | protocol §8（L2 設計）, §9（QI-GEO 接続設計）, README §12.5 | 文書のみ、コード変更なし |
| #6 | ドキュメント整備と完了確認 | 完了 | 本書、README §10・§12.1・§12.5・§13、protocol 第 4 版 | 4 コマンド成功、混入チェック 0 件（§5） |
| #7 | ライブ検証のトラッキング（全体ゴール） | 一部 | 上記 #1〜#6、QI-GEO 本体実装 #8〜#16（別チェックリスト） | ベースラインと手順は整備済み。QI-GEO 実装と H1/H2 パイロットは完了（`documents/qi-geo-checklist.md`）。L2 実行・固定プール本実験・H1 人手判定は未実施（§4） |

### 2.1 #1 対象データの取り込みと検証設計

- 判定: **完了**
- 成果物: `benchmarks/live/article.py`（`Article` / `fetch_article` / `extract_article` / `normalize_url`）、`benchmarks/live/queries.py`（`load_queries`）、`configs/live-cbx-queries.yaml`、`.gitignore`（`experiments/`・`.cassettes/` 等の除外）、`docs/live-validation-protocol.md`（第 1 版）、`tests/unit/test_live_article.py`、`tests/unit/test_live_queries.py`

| 受け入れ条件（issue #1） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 の実行結果。当時のテスト件数は 300 件、現在は 817 件（QI-GEO フェーズと次期検証のテスト追加後。`documents/qi-geo-checklist.md` §6） |
| 実ページ取得はローカルで 1 回確認し、本文文字数・抽出結果の概要を報告 | 完了 | 2026-12-20 取得。抽出 20,181 文字、`title` / `h1` は「CBX とは？成分・規制・安全性の現状（2026年版）」、版表示 `ページ Version：3.6`、JSON-LD `@type` は `Organization` / `Article` / `FAQPage` / `BreadcrumbList`（protocol §2.1）。HTML・本文はリポジトリに保存していない |
| GSC 由来の値・第三者の本文・秘密情報をコミットしない | 完了 | §5 の混入チェック。`configs/live-cbx-queries.yaml` は `query` / `source` / `note` のみ（件数・順位・クリック数なし） |

### 2.2 #2 OpenAI `web_search` クライアント

- 判定: **完了**
- 成果物: `src/qigeo/llm/web_search.py`（`WebCitation` / `WebSearchAnswer` / `OpenAIWebSearchClient`、再利用可能に `src/qigeo/llm/__init__.py` から公開）、`src/qigeo/urls.py`（`normalize_url`）、`tests/unit/test_web_search_client.py`

| 受け入れ条件（issue #2） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 引用 URL と `search_queries` の抽出、utm 付き URL の正規化、キー未設定の `MissingApiKeyError`、429 リトライ / 4xx 即エラー / 5xx 3 回で打ち切り、注釈なしは `citations=()` で成功 | 完了 | `tests/unit/test_web_search_client.py`（モックの responses、ネットワーク不要） |
| 既存テストを壊さない | 完了 | 当時 300 passed、現在 965 passed（`documents/qi-geo-checklist.md` §6） |
| 実 API の確認（任意、キーは環境変数のみ） | 完了 | 実 API での動作は #3 のベースライン計測（run `20261220T172627Z-eafbc856`）で確認した。確認内容（引用 URL・検索クエリ・usage）は protocol §6.1・§6.3 に記録 |

### 2.3 #3 ライブ引用計測ランナーと CBX ベースライン計測

- 判定: **完了**
- 成果物: `benchmarks/live/runner.py`、`configs/live-cbx.yaml`、`tests/unit/test_live_runner.py`、`docs/live-validation-protocol.md` §6

| 受け入れ条件（issue #3） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 実測の `run_id`、usage、費用、対象ページ引用率（クエリ単位の内訳）を報告 | 完了 | run `20261220T172627Z-eafbc856`（17 クエリ × 反復 1、`gpt-5.4-mini` / 報告モデル `gpt-5.4-mini-2026-03-17`）、usage 123,324 / 5,237 / 128,561、費用 0.116060 USD、対象ページ引用 0/17、サイト引用 0/17、17 クエリ中 12 クエリで `web_search` 発行。内訳は protocol §6.3 |
| 実測結果の生データはコミットせず、要約と方法だけを docs に書く | 完了 | `experiments/<run_id>/` は `.gitignore` 対象。リポジトリには `docs/live-validation-protocol.md` §6 の集計と手順のみ。回答本文は保存していない（文字数・SHA-256・引用・usage のみ） |

### 2.4 #4 CBX 記事での固定プール GEO 比較

- 判定: **完了**
- 成果物: `benchmarks/live/pool.py`、`benchmarks/live/pool_runner.py`、`benchmarks/live/_common.py`、`configs/live-cbx-pool.yaml`、`tests/unit/test_live_pool.py`、`docs/live-validation-protocol.md` §7

| 受け入れ条件（issue #4） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| パイロットの `run_id`、費用、optimizer 別の指標を報告 | 完了 | 本計測 run `20261220T180505Z-2bbed3db`（5 クエリ中 2 クエリ評価 × 5 optimizer × n=3、費用 0.169957 USD、usage 109,759 / 19,475 / 129,234）、クエリ選択スキャン run `20261220T180355Z-scan`（0.048860 USD）。`pawc` 平均は identity 0.8972、generic_llm 0.8063、`original_geo_statistics_addition` 0.7529、`original_geo_cite_sources` 0.7297、`original_geo_quotation_addition` 0.0417。mean_gain / WTR / WCP / DR は protocol §7.4 |
| 費用が事前見積りの上限（10 USD）を超えない | 完了 | 回答生成前の見積 0.324645 USD で判定して実行、実測 0.169957 USD（protocol §7.2） |
| 第三者ページ本文・GSC 生値をコミットしない | 完了 | 競合ページ本文は実行時取得のみで `results.jsonl` には URL・文字数・SHA-256・引用だけを記録（protocol §7.1）。混入チェックは §5 |

### 2.5 #5 公開後の効果測定手順と QI-GEO 接続設計

- 判定: **完了**（文書のみ、コード変更なし）
- 成果物: `docs/live-validation-protocol.md` §8（L2 設計: 実験デザイン、サンプリング、交絡、中止・判断基準、概算費用、統計の扱い、リスクと承認）、§9（QI-GEO 接続設計: `Optimizer.optimize(document, context)` への対応付け、必要部品、入力データ、検証計画 H1 / H2、ガードレール）、README §12.5 の参照

| 受け入れ条件（issue #5） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| 文書は `documents/plan.md` と矛盾しない | 完了 | plan.md §9「本フェーズではQI-GEOのアルゴリズム本体を実装しない」「評価用クエリを最適化処理に混入させない」と一致。protocol §9.2 は `OptimizationContext` にクエリを持たせない既存契約の上に設計している |

### 2.6 #6 ドキュメント整備と完了確認

- 判定: **完了**
- 成果物: `README.md` §10（公開前提の注意書き）、§12.1（テスト件数の固定値を削除）、§12.5（必要環境・出力先・注意の追記と本書へのリンク）、§13（本書の掲載）、本書、`docs/live-validation-protocol.md` 第 4 版、`docs/dod-checklist.md`・`documents/schedule.md` のテスト件数の整合

| 受け入れ条件（issue #6） | 判定 | 根拠 |
|---|---|---|
| 4 コマンドが成功 | 完了 | §6 |
| すべてのライブ検証 issue がクローズ可能な状態（根拠・結果・未実施事項が明記） | 完了 | §2（各 issue の判定と根拠）、§3（実測値と費用合計）、§4（未実施・制約） |

### 2.7 #7（トラッキング）

- 判定: **一部**（タスク #1〜#6 と QI-GEO 実装・H1/H2 パイロット #8〜#16 は完了、ゴール全体は L2 実行・固定プール本実験・H1 人手判定を待つ）
- タスクチェックリスト更新用の 1 行サマリ:

| issue | 結果（1 行） |
|---|---|
| #1 | CBX 記事取得・17 本のクエリセット・protocol 初版を作成（本文 20,181 文字、ページ本文はリポジトリに保存せず） |
| #2 | `OpenAIWebSearchClient` と URL 正規化を実装（モックでリトライ・注釈抽出・キー未設定を検証） |
| #3 | ベースライン計測 17 クエリ × 反復 1 を実行し、対象ページ引用 0/17・サイト引用 0/17、費用 0.116060 USD を記録 |
| #4 | 固定プール比較を 2 クエリ × 5 optimizer × n=3 で実行し、`pawc` は identity 0.8972 が最大で結論不能、費用 0.169957 USD |
| #5 | L2（公開後の効果測定手順）と QI-GEO 接続設計を protocol §8・§9 に文書化 |
| #6 | README・protocol の最終化、本書の作成、混入チェック、4 コマンドの再検証を実施 |

---

## 3. 実測結果の要約

| # | 内容 | `run_id` | 条件 | 主な結果 | 費用 (USD) |
|---|---|---|---|---|---|
| #3 | ベースライン | `20261220T172627Z-eafbc856` | 17 クエリ × 反復 1、`gpt-5.4-mini` | 対象ページ引用 0/17、サイト引用 0/17、引用合計 23（平均 1.35）、17 クエリ中 12 で `web_search` 発行 | 0.116060 |
| #3 | 反復による非決定性の確認 | `20261220T172902Z-bfcf0c15` | 2 クエリ × 反復 2 | 対象ページ引用 0/4。同じ `cbx とは` でも反復で検索の有無・引用数が変わった | 0.020340 |
| #4 | クエリ選択スキャン | `20261220T180355Z-scan` | 7 クエリ × 1 | 引用外部 URL 数から 5 本を採用（`cbx 安全性` 3、`cbx リキッド 違法` 2、`cbx とは 大麻` 2、`cbx 指定薬物` 2、`cbx 成分` 1） | 0.048860 |
| #4 | 固定プール比較本計測 | `20261220T180505Z-2bbed3db` | 5 クエリ中 2 クエリ評価 × 5 optimizer × n=3 | `pawc` 平均は identity 0.8972 が最大、他 4 手法は 0.0417〜0.8063。サンプル不足で結論不能 | 0.169957 |

実 API 費用の合計: 0.116060 + 0.020340 + 0.048860 + 0.169957 = **0.355217 USD（≒ 0.355 USD）**。

- いずれも当時の `configs/pricing.yaml` のトークン単価のみによる概算であり、`web_search` ツール呼び出し自体の追加課金とページ取得の通信費は含まない（当時の記録で書き換えない）。#17 で追加課金（$10 / 1k calls、確認日 2026-12-21 UTC）を pricing に反映し、web_search 課金込みの換算は protocol §6.7 に追記した（ライブ検証フェーズ下限 37 回で約 0.725217 USD）。
- このほかに #3 の補足確認が 1 回（`cbx 大麻` を直接叩いて注釈の付き方を確認、約 0.0046 USD、protocol §6.6）あり、これを含めると約 0.360 USD。
- 生データは `experiments/<run_id>/` にあり、リポジトリには集計と手順だけを残す。

---

## 4. 未実施・制約

- **QI-GEO 本体は実装済み**（issue #8〜#10・#15・#16）。`src/qigeo/optimizers/qi_geo/` に段階 01〜08・ガードレール・診断を実装し、`qi_geo:` 設定は `benchmarks/runner.py` と `benchmarks/live/pool_runner.py` に接続した（protocol §9・§11）。H1 は LLM 判定で主クエリ 3 回・言い換え 1 回とも不支持（人手 2 名の判定の実施・回収は未実施、キットは #21 で整備）。H2 は固定プール・パイロットで結論不能、本実験（#19、17 クエリ × 12 optimizer、9 評価クエリ・回答 324 本）でも `qi_geo` は `identity` 比 `pawc` -0.0304（95% CI は 0 を含む）で改善の証拠なし。保護セクションのレビュー運用は #20 で整備した（実レビューは未実施）。残る未実施・制約（人手判定、H2 の独立 2 回目、H3 本格検証・H4、L2、`web_search` 実請求額の確認）は `documents/qi-geo-checklist.md` §4。
- **L2（公開後の前後比較）は未実施**。対象記事の改稿（別リポジトリ・サイト側のコンテンツゲート）と費用の承認待ち。手順・判断基準・概算費用は protocol §8。n=2 反復／日、上限 15 USD（延長 25 USD）は提案値で、実行前に承認が必要。
- **固定プール評価は 2 クエリのみ**。5 クエリ中 3 クエリが実行時にスキップされ（外部 URL なし 2 件、競合取得失敗 1 件）、回答は合計 6 本。optimizer 間の差は有意とは言えない。
- **記事後半 6,000 文字以降は未検証**。対象記事は 20,181 文字を先頭 6,000 文字に切り詰めて比較した（protocol §7.2）。
- **`web_search` の追加課金は当時の記録では未算入**。#17 で `configs/pricing.yaml` に `web_search_per_1000_calls_usd: 10.00`（確認日 2026-12-21 UTC、`gpt-5.4-mini` 固有料金は公式表に無いため GA `web_search` の既定料金を前提）を追加し、呼び出し回数と費用を記録する。過去の実行は書き換えず換算表（protocol §6.7）で補足した。実請求額は未確認。
- **関門①（取得・選択）は未計測**。引用 URL は回答の注釈（`url_citation`）ベースで、検索結果の候補集合や対象ページが候補に入ったかを取得できない（protocol §6.6）。
- **本番記事は別リポジトリ**。本文の修正は本リポジトリから行わず、サイト側のコンテンツゲートを通す（protocol §5.1）。
- **ベースラインは反復 1**。分散は未評価で、`cbx とは` は同じ入力でも反復で結果が変わった。変更後の比較は同じ条件で複数回実行する前提（protocol §4.5・§6.6）。
- **ページ取得は実行のたびに取り直す**。HTML と本文はリポジトリに保存していないため、記事が更新されれば本文 SHA-256 と抽出文字数が変わる（protocol §2.1）。

---

## 5. 秘密情報・外部データの混入チェック（2026-12-20 実行）

対象は追跡ファイル全体（`git ls-files` と未追跡の本書、計 123 ファイル。2026-12-20 実行当時。QI-GEO フェーズ後の混入チェックは `documents/qi-geo-checklist.md` §5）。リポジトリ公開設定は public であるため、追跡ファイルは公開前提で確認した。本書は検索パターンと検索例を引用しているため、5・9・10 行の件数には本書自身の記載が含まれる（表の下の注記を参照）。

| # | 対象 | 検索コマンド | 該当件数 | 判定 |
|---|---|---|---|---|
| 1 | 追跡ファイルに `.env` / `experiments/` / `.cassettes/` / `__pycache__` / `.pyc` が含まれない | `git ls-files \| grep -nE '(^\|/)\.env\|^experiments/\|\.cassettes\|__pycache__\|\.pyc$'` | 0 | 混入なし（`.gitignore` に `experiments/`、`.cassettes/`、`.env`、`__pycache__/` あり） |
| 2 | API キー様文字列（`sk-` / `sk-proj-`） | `git ls-files -z \| xargs -0 grep -lE 'sk-(proj-)?[A-Za-z0-9_-]{8,}'` | 0 ファイル | 混入なし |
| 3 | `Bearer` + 長文字列 | `git ls-files -z \| xargs -0 grep -lE 'Bearer [A-Za-z0-9._-]{16,}'` | 0 ファイル | 混入なし |
| 4 | `OPENAI_API_KEY=` への実値代入 | `git ls-files -z \| xargs -0 grep -lEi 'OPENAI_API_KEY[=:][[:space:]]*["\']?[A-Za-z0-9_-]{8,}'` | 0 ファイル | 混入なし（`README.md` §12.4 は `export OPENAI_API_KEY="..."` の例示のみ） |
| 5 | GSC 生値（`impressions` / `clicks` / `ctr` / `position` と数値の組） | `git ls-files -z \| xargs -0 grep -nEi '(impressions\|clicks\|ctr\|position)[^a-zA-Z]{0,4}[:=]?[[:space:]]*[0-9]'` | 7 行（5 ファイル。うち 1 行は本書） | 混入なし。GSC の実値ではない 6 行の内訳: `benchmarks/live/runner.py:40` の `first_citation_position` の説明、`tests/unit/test_live_queries.py:248` の `entry["impressions"] = 467`（未知キーを拒否する合成フィクスチャ）、`tests/unit/test_live_runner.py:290/413/436` の `first_citation_position` のアサート、`third_party/geo_optim/prompts/geval/subjpos_detailed.txt:3` の上流プロンプトの "Subjective Position (1-5)"。残る 1 行は本表自身の記載 |
| 6 | GSC 取得 JSON の断片 | `git ls-files -z \| xargs -0 grep -lE '"(rows\|startDate\|endDate\|dimensionFilterGroups)"'` | 0 ファイル | 混入なし（取得条件は protocol §2.2 と `benchmarks/live/queries.py` の説明文のみ） |
| 7 | クエリセットへの数値混入 | `configs/live-cbx-queries.yaml` の目視と `tests/unit/test_live_queries.py::test_load_queries_rejects_unknown_entry_key` | キーは `query` / `source` / `note` のみ | 許容。クエリ文字列（例 `cbx 大麻`）は設計上コミットする。表示回数・クリック数・順位は入れていない |
| 8 | 第三者の本文 | 追跡ファイルの拡張子の確認と、競合ドメイン名の検索 | HTML・取得 JSON は 0 ファイル | 混入なし。拡張子は py / md / yaml / txt / toml / lock と LICENSE のみ。ドメイン名は protocol §6.5 の引用先集計（ドメイン名の列挙のみ）にある |
| 9 | 対象記事の本文 | `git ls-files -z \| xargs -0 grep -nE 'おすすめ商品\|CBXランキング\|ページ Version'` | 7 行（4 ファイル。うち 2 行は本書） | 混入なし。他はサイトのウィジェット名が抽出除外規則の説明（`benchmarks/live/article.py:95`、protocol §2.1）と合成テストフィクスチャ（`tests/unit/test_live_article.py`）に、`ページ Version：3.6` が protocol §2.1 のメタデータにあるのみで、本文は無い |
| 10 | 開発用 URL・内部ホスト名 | `git ls-files -z \| xargs -0 grep -lEi 'localhost\|127\.0\.0\.1\|(stg\|dev\|internal\|staging)\.(thch\|routeflags)'` | 1 ファイル（本書のみ） | 混入なし。ヒットは本書が検索パターンを引用している部分（`localhost` の語）。他に開発用 URL・内部ホスト名は無く、記載 URL は対象サイト、上流リポジトリ・HF・arXiv・公開ドキュメントのみ |
| 11 | リポジトリ公開設定と記述の整合 | `gh repo view smapira/query-implied-geo-benchmark --json visibility` | `PUBLIC` | 確認済み。README §10 の「非公開リポジトリ」記述を公開前提の注意書きに更新した（issue #6）。公開設定自体は変更していない |

注記: 上記の件数は、本書を含む 123 ファイルに対して 2026-12-20 に実行した結果。本書は検索パターンと検索例を本文に引用しているため、5・9・10 行の集計には本表の該当行自身（9 行は §2.1 の版表示も）が含まれる。いずれも GSC の実値・秘密情報・第三者の本文ではない。2・3・4・6 行は本書を加えても 0 件のままである。

---

## 6. 受け入れコマンド実行結果（2026-12-20、issue #6）

| コマンド | 結果 |
|---|---|
| `uv run ruff check .` | All checks passed! |
| `uv run ruff format --check .` | 74 files already formatted |
| `uv run pytest -q` | 463 passed（unit 450 + integration 13） |
| `uv run python tools/verify_provenance.py` | OK（exit 0） |

`third_party/geo_optim/LICENSE` は HEAD とバイト一致（SHA-256 `1eb85fc9…`、CRLF を保持。`.gitattributes` の `third_party/geo_optim/** -text`）。QI-GEO フェーズ（issue #13）・次期検証（issue #22）・恒久対応フェーズ（issue #34）後の最終検証は `documents/qi-geo-checklist.md` §6 を参照（910 passed / 105 files / テストファイル 40 件）。

---

## 7. 関連ドキュメント

- `docs/live-validation-protocol.md`（第 6 版）— 検証設計、指標定義、§6 ベースラインと `web_search` 換算表、§7 固定プール比較、§8 L2 設計、§9 QI-GEO 接続設計、§10 完了状況、§11 QI-GEO 実装・H1/H2/H3 検証記録・レビュー手順・人手判定キット
- `documents/qi-geo-checklist.md` — QI-GEO 実装フェーズ（issue #8〜#13・#15・#16、トラッキング #14）の完了状況・費用合計・未実施事項・混入チェック
- `documents/plan.md` §9（QI-GEO の位置づけ・クエリ混入防止）、§12（Definition of Done）
- `docs/dod-checklist.md` — GEO-optim/GEO 統合の Definition of Done 15 項目（本書とは別の適用、テスト件数と QI-GEO 実装状況は 2026-12-21 時点に更新、判定は不変）
- `documents/schedule.md` — 実装スケジュール（E1〜E21、QI-GEO フェーズ Q1〜Q6、次期検証フェーズ R1〜R6）
- `README.md` §10（公開前提の注意）、§12.4（API キーの扱い）、§12.5（ライブ検証・QI-GEO の実行方法）
