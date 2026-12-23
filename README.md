# Query-Implied GEO Benchmark

Query Implied Generative Engine Optimization（QI-GEO）の再現実験および有効性の検証を目的とした、研究開発リポジトリです。

## 1. 研究目的

対象となる検索クエリを事前に与えることなく、文書の意味構造から潜在的な検索意図を推定し、コンテンツを最適化することで、生成AI検索における引用率および可視性が改善するかを検証します。

本プロジェクトでは、以下の3点を主要な研究目的とします。

- QI-GEOのアルゴリズムの再現性検証
- 日本語コンテンツおよび実際の生成AI検索サービスにおける有効性の検証
- 自社LLMO／GEOツールへの技術的な統合可能性の評価

## 2. 検証仮説

- H1：検索クエリを明示的に与えなくても、文書の意味構造から潜在的な検索意図を推定できる。
- H2：情報ギャップを補完する局所的な文書編集によって、生成AI検索における引用率が向上する。
- H3：検索クエリの表現が変化しても、最適化による改善効果が一定程度維持される。
- H4：本手法は日本語および実際のWebコンテンツにも適用可能である。

現状（2026-12-22）: **H1〜H4 はすべて不支持・改善の証拠なし**。H1 は主クエリの LLM 判定 5 回（#11・#15・#16・#18・#38 後）でいずれも不支持（カバレッジ 47.1% → 41.2% → 11.8% → 11.8% → 5.9%、見出しベースライン 100%、妥当性 5/5）。人手判定は評価者 1 名（オーナー）で実施し 7/17 = 41.2%・基準 50% 未満（2 名目・κ は行わない、§11.11.7）。H2 は固定プール本実験（#19、9 評価クエリ・回答 324 本）で `qi_geo` の `pawc` 0.8000 が `identity` 0.8304 を下回り（mean_gain -0.0304、95% CI [-0.0776, +0.0197]）、#38 修正後の再測定（5 評価クエリ、`20261222T135241Z-db44cc5e`）も 0.8230 対 0.8353（mean_gain -0.0123、95% CI [-0.1033, +0.1068]）で改善の証拠なし（§11.9・§11.12）。**H3 の本格検証**（#28、§9.5.4・§11.13）は、拡張言い換えセット（`configs/live-cbx-paraphrases-expanded.yaml`、17 意図 × 4 本 = 68 本）での H1 評価が 8/68 = 11.8%（不支持）、固定プール（34 本 × 6 optimizer × n=3、15 評価クエリ・回答 270 本）が mean_gain -0.0035（95% CI [-0.0648, +0.0658]）で不支持。**H4** は追加ページ（CBD 記事、見出し・FAQ から作ったクエリ 17 本）の H1 評価が 4/17 = 23.5%（参考値）、実 GSE（OpenAI `web_search`、`--force-search`、15 クエリ）の対象 URL 引用が CBX 記事 0/15・CBD ページ 0/15 だった（§11.13.2〜§11.13.4）。Perplexity・Gemini の横断計測は API キー・契約が無く未実施。L2（公開後の効果測定）は候補文書が弱いためクローズし再構築（§11.12.3）。`web_search` の追加課金（$10 / 1k calls、`gpt-5.4-mini` 固有料率は未公表のため前提値）は #17 で pricing に反映済みで、実請求額の確認はスコープ外（§11.12.3）。判定基準・閾値は変更していない。詳細は `docs/live-validation-protocol.md` §11（H3 は §11.8・§11.13、H2 本実験は §11.9、保護セクションのレビューは §11.10、人手判定は §11.11、#38 後は §11.12）と `documents/qi-geo-checklist.md`。H1〜H4 がすべて不支持になったことを受けて、オーナー判断（2026-12-22）で**検証の設計（クエリ・判定・編集）を作り直す**方針を採り、設計案を protocol §13 と issue #40 に置いた（未確定・API 呼び出しなし）。対象文書は固有のサイトを使わず抽象化した文書にする（同判断）。ユーザーに実際に使ってもらいフィードバックをもらう形式を用意し、記入シート・手順・検査/集計の道具を置いた（§13.5、`docs/user-feedback.md`）。GEO-Bench 上での QI-GEO 再現（#33、run `20261221T150007Z-7c5b2dd1`、30 件・n=3、4.16297625 USD）では `qi_geo` の点推定は PAWC +0.0202（相対 +23.3%、95% CI [-0.0038, +0.0510]）、citation_rate 0.7222→0.7667（+4.44pt）、主観 G-Eval（5 件）2.9905→3.0286（+1.27%、95% CI [-0.2095, +0.2286]）で論文と同方向だが、CI は 0 を含み主観 +17.6% と WTR 0.70 は再現できなかった（**部分的一致・結論不能**）。詳細は `docs/reproduction-protocol.md` §8・`docs/live-validation-protocol.md` §12。恒久対応フェーズ（S1〜S5、issue #30〜#34）で、ドキュメント整合の自動検査（`tools/check_docs_consistency.py`）・オーナー向けのオフライン一括確認（`tools/doctor.py`、22 項目。`--online` で実 LLM 最小スモークを 1 回だけ追加実行し計 23 項目）・承認済みの保護セクション編集を計測に反映する `review_file`（issue #32）・手順書 [docs/owner-runbook.md](docs/owner-runbook.md) を整備した。作業範囲と未実施事項は `documents/qi-geo-checklist.md`、タスクの直列計画は `documents/schedule.md` §2.3。オフライン確認は費用 0 で、人手が要るのは保護セクションのレビュー・H1 の人手判定・実測の追加実行だけ。判定基準・閾値・プロンプト・ガードレールは結果を見ても変更していない。

## 3. 処理パイプライン

| Phase | 処理 | 概要 |
|---|---|---|
| 01 | Document Extraction | 対象文書の取得・構造化 |
| 02 | Coreference Resolution | 共参照解決 |
| 03 | Relation Extraction | エンティティおよび関係の抽出 |
| 04 | Knowledge Graph Mapping | 知識グラフへの対応付け |
| 05 | Graph Expansion | 1ホップによる関連概念の探索 |
| 05.5 | Search Intent Inference | 文書から検索意図（意図・検索クエリ・根拠）を推定 |
| 06 | Information Gap Detection | 未充足情報の抽出 |
| 07 | Gap Ranking | 収束度・関係の重要度による順位付け |
| 08 | Anchored Optimization | アンカーに基づく局所的な文書編集 |
| 09 | Evaluation | 最適化前後の比較・効果測定 |

## 4. 実験設計

### 4.1 ベンチマークによる再現実験

GEO-BenchおよびExtendedGEOBenchの利用可能性を調査し、固定された検索候補文書群における最適化効果を測定する。

### 4.2 比較対象

| 実験群 | 最適化手法 |
|---|---|
| Control | 最適化なし |
| Baseline A | 一般的なLLMによる文書最適化 |
| Baseline B | 検索クエリを明示したGEO |
| Treatment | Query Implied GEO |

評価用クエリはTreatmentの最適化処理には与えず、評価時にのみ使用する。

Treatment の QI-GEO は `src/qigeo/optimizers/qi_geo/` に段階 01〜08 と 05.5（検索意図推論）を実装済み（issue #8〜#10、#15・#16 で出力上限と編集設計を修正。#11 でランナー統合と H1、#12 で H2 パイロット、#19 で H2 本実験）。編集はアンカーブロックへの追記型局所編集（論文 §IV.E）で、数値・引用の創作禁止、局所性、保護セクション、主張保持のガードレールを既定で有効にする。設定は `qi_geo:` の 11 キー（既定値は `docs/live-validation-protocol.md` §9.3、例は `configs/live-cbx-qi-geo-h1.yaml`・`configs/live-cbx-qi-geo.yaml`・`configs/live-cbx-full-pool.yaml`）。実装と検証の記録は同書 §11、完了確認は `documents/qi-geo-checklist.md`。

### 4.3 実環境における検証

以下の生成AI検索サービスを対象候補とし、利用可能なAPIおよび検索機能を通じて検証する。

- OpenAI / ChatGPT
- Google / Gemini
- Anthropic / Claude
- Perplexity

固定検索プールでの再現実験と実サービスでの検証結果は区別して管理する。

## 5. 評価指標

| 指標 | 内容 |
|---|---|
| Citation Rate | 対象文書の引用率 |
| PAWC | 引用量および回答内の引用位置を考慮した指標 |
| Mention Rate | 対象ブランド・サービスの言及率 |
| Subjective Score | 回答への貢献度・関連性等の評価 |
| Win-Tie Rate | 最適化前と比較して同等以上となった割合 |
| Downside Risk | 最適化による悪化の程度 |
| Factual Accuracy | 追加情報の事実正確性 |
| Semantic Preservation | 原文の意味・情報の保持率 |
| Execution Cost | 実行に要するAPI・計算資源の費用 |
| Execution Time | 処理時間 |

モデル、バージョン、実行日時、プロンプト、検索条件および実験データを記録し、実験の再現性を確保する。

> **実装スコープ（2026-12-20 時点）**: 本リポジトリで実装・検証済みの指標は Citation Rate、Word Count Impression / PAWC（客観指標）、Subjective Score（G-Eval 再実装、既定で無効）、Win-Tie Rate / Downside Risk / Worst Case Performance / Mean Gain（派生指標）、Execution Cost / Execution Time です。上表のうち **Mention Rate / Factual Accuracy / Semantic Preservation は今回のスコープ外** です（`documents/schedule.md` 決定事項 U11、`docs/implementation-plan.md` §10 U11）。詳細は §14 と `docs/dod-checklist.md` を参照してください。

## 6. 既存システムとの連携

自社開発のAI Citation Monitorとの連携を想定する。

- QI-GEO：コンテンツの分析・最適化
- AI Citation Monitor：引用率・言及率の計測

最適化と効果測定を分離することで、各最適化アルゴリズムを独立して比較・評価できる構成を目指す。

## 7. 実装ロードマップ

- [ ] Phase 1：論文の分析・再現仕様の策定
- [ ] Phase 2：関係抽出および知識グラフの構築
- [ ] Phase 3：情報ギャップの検出・ランキング
- [ ] Phase 4：アンカーに基づく文書最適化
- [ ] Phase 5：既存ベンチマークによる再現実験
- [ ] Phase 6：日本語コンテンツによる評価
- [ ] Phase 7：実際の生成AI検索サービスによる検証
- [ ] Phase 8：AI Citation Monitorとの統合評価

## 8. 制約および未確定事項

原論文において実装の詳細が明示されていない部分については、独自の実装仮説を設定し、原論文の仕様と区別して記録する。

- 知識グラフの選定
- 関係抽出モデルの選定
- 情報ギャップのスコアリングパラメータ
- 評価用LLMの選定
- 公式コードおよびデータセットの利用可能性
- 実行コストと計算資源

本プロジェクトは、論文の主張を前提として採用するものではなく、独立した実験によって検証するものである。

## 9. 参考資料

- Ramakrishna, S., & Andreopoulos, W. B. (2026). *Query Implied Generative Engine Optimization*. arXiv:2609.27845v1 [cs.IR]. https://arxiv.org/abs/2609.27845  
  ライセンス: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- 文書から潜在的な検索意図を読む。Query Implied GEO 2026  
  https://blog.routeflags.com/2026/12/19/query-implied-geo/

QI-GEO の実装（`src/qigeo/optimizers/qi_geo/`）は、上記論文 v1 の §IV.B〜E の記述に基づく独立実装です。論文の本文・図表・プロンプト・コードは取り込んでおらず、著者および San Jose State University とは関係のない独立検証であり、著者による承認や関与はありません。数値の再現結果は論文の主張値ではなく、本リポジトリの実測値です（`docs/reproduction-protocol.md` §8）。関連して、著者による修士プロジェクト（SJSU ScholarWorks ETD 1755、DOI: 10.31979/etd.2puc-f7uh）は本文の公開が 2027-05-22 まで制限されているため参照していません。

## 10. ライセンス・機密性

本リポジトリのソースコードとドキュメントは **GNU General Public License v3.0 or later（GPL-3.0-or-later）** で提供します（全文は `LICENSE`）。ただし `third_party/geo_optim/` 以下に含まれる上流 GEO-optim/GEO のコードとプロンプト資産は Apache License 2.0 のままであり、`third_party/geo_optim/LICENSE` と `THIRD_PARTY_NOTICES.md` に従います。

QI-GEO 論文（arXiv:2609.27845v1）は CC BY 4.0 で公開されています。本リポジトリの QI-GEO 実装（`src/qigeo/optimizers/qi_geo/`）は同論文の記述に基づく独立実装であり、著者および San Jose State University とは関係のない独立検証です（出典・ライセンス・非関与の詳細は §9 と `THIRD_PARTY_NOTICES.md`）。

本リポジトリは GitHub 上で公開（public）されています。公開前提で扱うのはソースコードとドキュメントであり、次のものはリポジトリに書きません（`docs/live-validation-protocol.md` §5）。

- API キー等の秘密情報（環境変数経由でのみ渡す。`.env` は `.gitignore` 対象）
- Google Search Console の生値（表示回数・クリック数・表示順位、取得 JSON）と顧客情報
- 取得した第三者ページの本文、生成 AI 検索の回答本文
- 保護セクションのレビューキュー、H1 盲検シート・候補一覧・集計結果（クエリ文字列・ギャップ説明・人手判定を含む）
- GEO-Bench のデータ内容（CC BY-SA 4.0）

実行結果・取得データは `experiments/<run_id>/`（`.gitignore` 対象）にのみ保存します。上の一覧のものは、リポジトリが公開設定であってもコミットしません（2026-12-20、issue #6 で公開設定を確認して本書の記述を更新）。

Copyright © 2026 ROUTE FLAGS Inc.

---

## 11. セットアップ

### 11.1 前提

- Python 3.12（`.python-version` に `3.12` を指定。`uv` が Python 3.12 を管理・導入する）
- パッケージ管理: `uv`（`uv.lock` で依存バージョンを固定）
- ネットワーク: 初回の依存取得、NLTK データ取得、GEO-Bench の初回ダウンロードに必要（取得後はオフライン利用可）

### 11.2 依存関係の同期

リポジトリルートで実行する。

```sh
uv sync --locked
```

`.python-version` と `uv.lock` に従って Python 3.12 と固定バージョンの依存関係が `.venv/` に導入される。

### 11.3 NLTK の `punkt_tab` 取得

`paper` モードの `nltk.word_tokenize` は英語の `punkt_tab` を必要とする。未取得の場合は一度だけ実行する。

```sh
uv run python -c "import nltk; nltk.download('punkt_tab')"
```

### 11.4 GEO-Bench の取得

GEO-Bench（Hugging Face `GEO-Optim/geo-bench`、revision `d60a5051227ab4b7e8f63429a3d25a574a827f9f`）は初回実行時に約 87.6 MB ダウンロードされ、ローカル HF キャッシュ（リポジトリ外）に保存される。データセットの内容（CC BY-SA 4.0）はリポジトリに含めない・コミットしない（`experiments/` は `.gitignore` 対象）。取得後は `HF_HUB_OFFLINE=1`（必要なら `HF_DATASETS_OFFLINE=1`）でオフライン利用できる。

### 11.5 環境診断（doctor）（既定は費用 0・API キー不要）

セットアップ後、[docs/owner-runbook.md](docs/owner-runbook.md) の手順に沿って、まず次の 1 コマンドで環境・設定・`experiments/` の状態・ツールの機構をオフライン確認する。

```sh
uv run python tools/doctor.py
# pytest を省いて短時間で確認する場合: uv run python tools/doctor.py --skip-tests
# 機械可読出力: uv run python tools/doctor.py --json

# 実 LLM 最小スモークを 1 回だけ実行するオンライン確認（要 OPENAI_API_KEY、費用目安 約 $0.03、上限 budget_usd 0.1 USD）
set -a; . ./.env; set +a
uv run python tools/doctor.py --online
```

`tools/doctor.py` は標準ライブラリのみ・ネットワーク不要・費用 0 で、検証コマンドの実行、`configs/` の主要設定の `--dry-run` と `configs/pricing.yaml`・`configs/live-cbx-queries.yaml` の読み込み、`experiments/<run_id>/` の一覧、一時ディレクトリでのオフライン演習（保護セクションのレビュー・H1 人手判定・Fake LLM スモーク）を順に実行し、✅/❌ と「次にやること」を表示する（4 グループ 22 項目）。すべて ✅ なら exit 0、❌ があれば exit 1。

`--online` を付けたときだけ、`benchmarks/runner.py --config configs/real-smoke.yaml` 相当の実 LLM 最小スモークをサブプロセスで 1 回だけ実行し、`[5/5] オンライン確認` の 1 項目を加える（計 5 グループ 23 項目）。`OPENAI_API_KEY` が無い・空なら実 API を呼ばず ❌ とヒント（`set -a; . ./.env; set +a`）を出し、キーの値は表示しない。実行後は通常の `experiments/<run_id>/manifest.json` を読み、`error` が空・`cost_usd` が null でなく・`budget_usd` 以内なら ✅ として model・run_id・`cost_usd`・所要時間・出力先と、`results.jsonl` から `identity` と `original_geo_statistics_addition` の `pawc` / `word_count_impression` / `citation_rate` の平均を表示する。`--json` の出力にも `online` の結果を含める。オフライン確認の後は [docs/owner-runbook.md](docs/owner-runbook.md) の「② 安い順の実測メニュー」へ進む。

## 12. 実行方法

すべてリポジトリルートで実行する。

### 12.1 テスト・lint（ネットワーク不要）

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run python tools/check_docs_consistency.py
```

`pytest` はユニットテスト（`tests/unit/`）と統合テスト（`tests/integration/`）を全件実行する。件数はテストを追加するたびに増えるため、ここには固定値を書かず `uv run pytest -q` の出力で確認する。ネットワークアクセスは不要（GEO-Bench がローカル HF キャッシュに無い場合、実データを使う結合テストはスキップされる）。

`tools/check_docs_consistency.py` はドキュメントの整合を検査する（`AGENTS.md`・`README.md`・`documents/*.md`・`docs/**/*.md` の相対リンク、バッククォート内のリポジトリパス、`docs/live-validation-protocol.md` の節参照、`AGENTS.md` §3.4 と `documents/schedule.md` の issue 一覧）。違反があれば種類・ファイル・行を列挙して exit 1、0 件なら `OK:` を出して exit 0 を返す。標準ライブラリのみ・ネットワーク不要。ドキュメントを更新したら実行する。

最終確認の 6 コマンドは、この節の 4 コマンドに §12.2 の `uv run python tools/verify_provenance.py` と §11.5 の `uv run python tools/doctor.py` を加えたもの。issue #34 時点の結果は `documents/qi-geo-checklist.md` §6 にある（`pytest -q` は 910 passed、`ruff format --check .` は 105 files）。

### 12.2 プロヴェナンス検証

```sh
uv run python tools/verify_provenance.py
```

`third_party/geo_optim/UPSTREAM.md` に記録された SHA-256 と vendored ファイルを照合し、全件一致なら exit 0、不一致・欠落があれば exit 1 を返す。

### 12.3 Fake LLM スモーク（費用 0）

```sh
uv run python benchmarks/runner.py --config configs/smoke.yaml
```

1 クエリ・5 文書・`identity` + `original_geo_statistics_addition`・回答 5 本を Fake LLM で実行し、`experiments/<run_id>/manifest.json` と `experiments/<run_id>/results.jsonl` を生成する。費用は 0、外部ネットワークアクセスはない。`experiments/` は `.gitignore` 対象であり、結果・キャッシュはコミットしない。

### 12.4 実 LLM 最小スモーク（有料 API）

1. 認証情報を環境変数で設定する。

   ```sh
   export OPENAI_API_KEY="..."
   # OpenAI 以外の OpenAI 互換エンドポイントを使う場合のみ:
   export OPENAI_BASE_URL="https://<host>/v1"
   ```

   `.env` は `.gitignore` 済みだが、ランナーは `.env` を自動読み込みしない。環境変数として export すること。キーの値をファイル・ドキュメント・結果に書き込まないこと。

2. `configs/real-smoke.yaml` の `model` と `configs/pricing.yaml` の同名エントリの単価を確認し、必要なら変更する。登録値はサンプル・要確認である。API 応答が日付付きスナップショット名（実測では `gpt-5.4-mini-2026-03-17`）に解決される場合は、そのスナップショット名の単価キーも必要になる。

3. 実行する。

   ```sh
   uv run python benchmarks/runner.py --config configs/real-smoke.yaml
   ```

想定費用は `docs/real-smoke-cost-estimate.md` を参照（1 回あたり約 $0.023〜$0.122、典型的には約 $0.032、実測 $0.02826）。実行手順・結果の見方・再現性の注意は `docs/reproduction-protocol.md` を参照。

### 12.5 ライブ検証（自社サイト CBX ページ）

公開済みの自社 CBX ページ（https://www.thch-vape.shop/guide/substance/cbx）を対象に、実際の生成 AI 検索（OpenAI Responses API の `web_search`）での引用状況と、固定候補プールでの GEO 比較を計測する。設計・手順・結果・QI-GEO 接続設計は [docs/live-validation-protocol.md](docs/live-validation-protocol.md)、issue #1〜#7 の完了状況・実測値・未実施事項・混入チェックは [documents/live-validation-checklist.md](documents/live-validation-checklist.md)、オーナー向けの 1 枚手引き（オフライン確認 → 費用の安い順の実測メニュー → 人手作業 → 結果の読み方）は [docs/owner-runbook.md](docs/owner-runbook.md) を参照。オフライン確認は §11.5 の `uv run python tools/doctor.py`（費用 0・API キー不要、4 グループ 22 項目で、`configs/geobench-qi-geo.yaml` を含む 9 設定の `--dry-run` と 2 ファイルの読み込みも行う）。`--online` を付けると実 LLM 最小スモーク 1 回（1 クエリ・5 文書・n=5、費用目安 約 $0.03、上限 `budget_usd` 0.1 USD）が `[5/5] オンライン確認` として加わり、5 グループ 23 項目になる。

- 必要環境
  - `OPENAI_API_KEY`（§12.4 と同じく環境変数で渡す。ランナーは `.env` を自動読み込みしない）
  - ネットワーク: 対象ページ取得（標準ライブラリの `urllib.request`）と OpenAI API
  - GSC（Google Search Console）: クエリセットは `configs/live-cbx-queries.yaml` にコミット済みのため、計測だけなら GSC は不要。クエリを取得し直す場合のみ GSC の管理者権限がある環境で行い、生値（表示回数・クリック数・表示順位）はコミットしない（§10、`docs/live-validation-protocol.md` §5.3）

- ベースライン計測（17 クエリ × 反復 1）:

  ```sh
  set -a; . ./.env; set +a
  uv run python benchmarks/live/runner.py --config configs/live-cbx.yaml
  # 設定検証のみ（API を呼ばない）:
  uv run python benchmarks/live/runner.py --config configs/live-cbx.yaml --dry-run
  ```

  2026-12-20 時点の結果: 対象ページ引用 0/17、サイト引用 0/17、費用 0.116060 USD（トークン単価のみ。`web_search` 追加課金 $10 / 1k calls を含む換算は `docs/live-validation-protocol.md` §6.7 で 23 回なら 0.346060 USD）。17 クエリ中 12 クエリで `web_search` が発行された。

- 固定プール GEO 比較（関門②、2 クエリ評価 × 5 optimizer × n=3）:

  ```sh
  set -a; . ./.env; set +a
  uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-pool.yaml
  # 設定検証のみ:
  uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-pool.yaml --dry-run
  ```

  2026-12-20 時点の結果: `pawc` 平均は `identity` 0.8972 に対し他 4 手法が 0.0417〜0.8063 で、サンプル不足のため結論不能。費用 0.169957 USD。

- QI-GEO H1（実クエリなしで検索意図を推定、クエリは評価時のみ）:

  ```sh
  set -a; . ./.env; set +a
  uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1.yaml
  # 設定検証のみ:
  uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1.yaml --dry-run
  ```

  2026-12-21 時点の結果: 3 回実行（#11 `20261221T002720Z-c975831f` 0.245183 USD、#15 `20261221T005119Z-bca518bd` 0.176025 USD、#16 `20261221T011027Z-c7fb4a20` 0.160026 USD）し、判定はいずれも **H1 不支持**（カバレッジ 47.1% → 41.2% → 11.8%、見出しベースライン 100%、同数ベースライン 58.8% / 41.2%、妥当性 5/5）。#16 で追記型局所編集が 1 件（+98 文字）採用された。人手判定は評価者 1 名（オーナー）で実施し 7/17 = 41.2%（run `20261221T174422Z-93cee898`、基準 50% 未満、2 名目・κ は行わない。protocol §11.11.7）。

- QI-GEO H3 言い換えクエリ（H1 パイロット、17 本）:

  ```sh
  set -a; . ./.env; set +a
  uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1.yaml \
    --queries configs/live-cbx-paraphrases.yaml
  # 設定検証のみ:
  uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1.yaml \
    --queries configs/live-cbx-paraphrases.yaml --dry-run
  ```

  2026-12-21 時点の結果（#18 `20261221T033326Z-294e2c99`、費用 0.158048 USD、上限 1 USD）: `source: paraphrase` の 17 本（主クエリ 17 意図に 1 意図 1 本、QI-GEO の出力を見ずに主クエリと記事から作成）で、QI-GEO カバレッジ 2/17（11.8%）、見出しベースライン 17/17（100%）、同数ベースライン 12/17（70.6%）、妥当性 5/5。**H1 不支持**（1 回のみの実行で実行間変動が大きい。詳細は `docs/live-validation-protocol.md` §11.8）。`--queries` で既定のクエリセット（`configs/live-cbx-queries.yaml`）から切り替えられる。

- QI-GEO H3 本格検証（拡張言い換え 68 本での H1 評価と 34 本 × 6 optimizer の固定プール。issue #28、設計と事前登録は `docs/live-validation-protocol.md` §9.5.4）:

  ```sh
  set -a; . ./.env; set +a
  uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1-expanded.yaml
  uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-paraphrases-expanded-h2.yaml
  # 設定検証のみ:
  uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1-expanded.yaml --dry-run
  uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-paraphrases-expanded-h2.yaml --dry-run
  ```

  2026-12-22 に実行済み（§11.13）。H3a `20261222T150351Z-9a5c7bb2`（0.128 USD）: カバレッジ 8/68 = 11.8%、見出し 68/68、妥当性 5/5 → 不支持。H3b `20261222T150832Z-fa971f4a`（1.221 USD、15 評価クエリ・回答 270 本）: `pawc` `qi_geo` 0.7043 vs `identity` 0.7078、mean_gain −0.0035（95% CI [−0.0648, +0.0658]）→ 不支持。**H3 不支持**。拡張セットは `configs/live-cbx-paraphrases-expanded.yaml`（17 意図 × 4 本、すべて `source: paraphrase`。主クエリと記事だけから QI-GEO の出力を見ずに作成）。

- QI-GEO H4 本格検証（追加ページ CBD の H1 評価と、OpenAI `web_search` での引用計測。issue #28、protocol §9.5.4・§11.13）:

  ```sh
  set -a; . ./.env; set +a
  uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbd-qi-geo-h1.yaml
  uv run python benchmarks/live/page_report.py --url https://www.thch-vape.shop/guide/substance/cbx --live --force-search --heading-baseline
  uv run python benchmarks/live/page_report.py --url https://www.thch-vape.shop/guide/substance/cbd --live --force-search --heading-baseline
  ```

  2026-12-22 に実行済み: CBD ページの H1 評価 `20261222T151637Z-5d14fd7a`（0.206 USD）はカバレッジ 4/17 = 23.5%（参考値・CBX の事前登録基準には当てはめない）、見出し 17/17、同数 5/17、妥当性 4/5。引用計測は `20261222T152127Z-dfaaf934`（CBX、0.319 USD）・`20261222T151852Z-ae5f289a`（CBD、0.343 USD）で、どちらも web_search 15/15・対象 URL 引用 0/15。クエリは `configs/live-cbd-queries.yaml`（記事の見出し・FAQ から手作りした 17 本、`source: article`。実際のユーザー検索語ではない）。Perplexity・Gemini の横断は API キー・契約が無いため未実施。

- QI-GEO H2（固定プール・パイロット、5 クエリ × 3 optimizer × n=3）:

  ```sh
  set -a; . ./.env; set +a
  uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-qi-geo.yaml
  # 設定検証のみ:
  uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-qi-geo.yaml --dry-run
  ```

  2026-12-21 時点の結果（#12 `20261221T012404Z-81afe353`、費用 0.123608 USD）: 5 クエリ中 2 クエリ評価・回答 6 本。`pawc` 平均は `identity` 0.8500、`generic_llm` 0.8333、`qi_geo` 0.9167（`identity` 比 mean_gain +0.0667、WTR 1.0）で **結論不能**。`qi_geo` の編集は採用 1（+60 文字）・破棄 4（`protected_section` 3、`anchor_already_edited` 1）。本実験は次の箇条で実施した。

- QI-GEO H2 本実験（固定プール、17 クエリ × 12 optimizer × n=3）:

  ```sh
  set -a; . ./.env; set +a
  uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-full-pool.yaml
  # 設定検証のみ:
  uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-full-pool.yaml --dry-run
  ```

  2026-12-21 時点の結果（#19 `20261221T034350Z-b5f374d3`、費用 1.307671 USD、上限 5 USD、`web_search` 追加課金 0.11 USD を含む）: 17 クエリ中 9 クエリ評価・回答 324 本（8 クエリはスキップ: `no_external_citations` 6、`no_competitors_after_fetch` 2）。`pawc` 平均は `identity` 0.8304、`qi_geo` 0.8000（`identity` 比 mean_gain -0.0304、WTR 0.4444、クエリ単位ブートストラップ 95% CI [-0.0776, +0.0197]）、`generic_llm` 0.7387（-0.0917）。**H2 は支持されない（改善の証拠なし、点推定は悪化方向）**。`citation_rate` は固定プール条件で全条件 1.0000 の天井。`qi_geo` の編集は採用 1（+110 文字）・破棄 4（`protected_section` 2、`anchor_already_edited` 2）、`review_required` 2 試行。詳細は `docs/live-validation-protocol.md` §11.9。

- QI-GEO 保護セクション編集の人手レビュー（issue #20）:

  ```sh
  # 1) 診断からレビューキューを書き出す（LLM 呼び出しなし、API キー不要）
  uv run python benchmarks/live/qi_geo_review.py export --run-id <run_id>
  # 2) 2 名のレビュアーが experiments/<run_id>/qi_geo_review.yaml の
  #    decision / reviewer / note を記入する（decision: approve / reject / pending）
  # 3) approve の追記だけを適用し候補文書を書き出す
  uv run python benchmarks/live/qi_geo_review.py apply --run-id <run_id>
  # 書き出しを伴わない確認（件数・サマリのみ）:
  uv run python benchmarks/live/qi_geo_review.py export --run-id <run_id> --dry-run
  uv run python benchmarks/live/qi_geo_review.py apply --run-id <run_id> --dry-run
  ```

  保護セクション（規制・法律・薬機法・指定薬物・安全性・安全・医療・用量・用法・
  副作用。ブロック本文・包む見出しの階層・提案追記文・ギャップ根拠を照合）
  の編集提案は自動採用されず `review_required` で診断に残る（保護時の試行でも
  主張保持判定 `claim_check` を実行して記録する、#38・protocol §11.1.3）。
  `export` は
  `experiments/<run_id>/qi_geo_review.yaml`（各項目に `anchor_id`・元ブロックの
  抜粋・`addition`・`grounding`・ギャップの説明・破棄理由・`claim_check` の判定と
  `decision: pending` /
  `reviewer` / `note`）を書き、`apply` は `approve` の追記だけを連結して
  `experiments/<run_id>/cbx_candidate_<run_id>.txt` とサマリを出力する。
  `approve` 以外は適用せず、アンカー・ブロック本文の不整合、同じアンカーへの
  複数適用、数値・引用・URL・出典の追加は拒否する。出力先は `experiments/` 配下
  のみ（外は `--force` が必要）。手順・確認観点・ロールバックは
  `docs/live-validation-protocol.md` §11.10。2026-12-21 時点の worktree には
  実データの `experiments/` が無いため、合成診断で手順を確認した（`review_items`
  1 件・候補文書 149 → 245 文字）。

- 承認済み編集を含めた H2/H1 計測（issue #32）:

  ```sh
  # 1) 上記の保護セクションレビューで 2 名が approve したレビュー YAML を用意する
  # 2) 設定 YAML のトップレベルに review_file を指定する（例）:
  #    review_file: experiments/<run_id>/qi_geo_review.yaml
  uv run python benchmarks/live/pool_runner.py --config <config> --dry-run
  set -a; . ./.env; set +a
  uv run python benchmarks/live/pool_runner.py --config <config>
  ```

  `configs/live-cbx-qi-geo.yaml`・`configs/live-cbx-full-pool.yaml`・
  `configs/live-cbx-qi-geo-h1.yaml` にはコメントアウトした `review_file` の例が
  ある。`pool_runner.py` では `optimizers` に `qi_geo` があり
  `qi_geo.diagnostics: true` が必要（設定検証で拒否する）。指定時は `qi_geo` の
  最適化後に、その実行の診断と `review_file` を照合して `approve` の追記だけを
  適用し、その文書で回答を生成する（`--dry-run` は `review_file` の指定を表示）。
  `source_id` / アンカー / ブロック本文 / 基準・最適化文書の不一致はエラーで
  停止し、承認済みでもガードレール再検査で拒否した項目はスキップして記録する。
  `manifest.json` と `results.jsonl` の `optimized_document` レコードに `review`
  （適用件数、レビューファイルのパスと SHA-256、承認/却下/未承認/ガードレール
  拒否の件数）、診断 JSON に `review_applied` を記録する。`review_file` 未指定
  時は従来どおりで `manifest.json` の `review` は `null`。`qi_geo_h1.py` も同じ
  キーを受け付け、`optimized_document.txt` と記録に反映する（H1 のカバレッジ・
  妥当性は 01〜07 のギャップ評価なので変わらない）。手順は
  `docs/live-validation-protocol.md` §11.10.9。

- QI-GEO H1 の人手判定キット（盲検シート生成と κ 集計、issue #21）:

  ```sh
  # 1) 評価者ごとに盲検シートを書き出す（LLM 呼び出しなし、API キー不要）
  uv run python benchmarks/live/qi_geo_h1_human.py export --run-id <run_id> --reviewer 1
  uv run python benchmarks/live/qi_geo_h1_human.py export --run-id <run_id> --reviewer 2
  # 2) 2 名に候補一覧と自分のシートだけを渡し、covered に 0 / 1 を記入してもらう
  # 3) 回収した 2 名分のシートを集計する
  uv run python benchmarks/live/qi_geo_h1_human.py score --run-id <run_id>
  # LLM 判定（results.jsonl）との一致も併記する（任意）:
  uv run python benchmarks/live/qi_geo_h1_human.py score --run-id <run_id> \
    --llm-judgments experiments/<run_id>/results.jsonl
  # 書き出しを伴わない確認:
  uv run python benchmarks/live/qi_geo_h1_human.py export --run-id <run_id> --reviewer 1 --dry-run
  uv run python benchmarks/live/qi_geo_h1_human.py score --run-id <run_id> --dry-run
  ```

  `export` は `experiments/<run_id>/qi_geo_h1_human_r<reviewer>.csv`
  （`query_id`・`query`・`covered`・`matched_gap_index`・`note`）と、ルーブリックと
  上位 5 ギャップの一覧 `experiments/<run_id>/qi_geo_h1_human_candidates.md` を書く。
  シートにはクエリの出所（gsc / article / paraphrase）・条件名・LLM 判定・H1 仮説を
  含めず、行の並びは固定 seed（既定 0、`--seed` で変更）のシャッフルにして元の
  順序（出所ごとの並び）を隠す。`score` は評価者別カバレッジ、両者一致の covered、
  一致率、Cohen's κ（`κ = (p_o - p_e) / (1 - p_e)`、標準ライブラリのみの自前実装）、
  不一致項目、source 別内訳、H1 基準（§9.5.1 の 50% 以上）への当てはめ（参考値）を
  `experiments/<run_id>/qi_geo_h1_human_score.json` と
  `experiments/<run_id>/qi_geo_h1_human_report.md` に出す。入力の欠損・不正値・
  重複 ID・2 名の ID 集合不一致はエラーで停止し、ファイルを書かない。出力先は
  `experiments/` 配下のみ（外は `--force` が必要）。手順と集計の定義は
  `docs/live-validation-protocol.md` §11.11、判定は §9.5.1。2026-12-21 時点の
  worktree には実データの `experiments/` が無いため、合成診断と合成 CSV で
  `export` → `score` を確認した（人手判定は評価者 1 名で実施し 7/17 = 41.2%、protocol §11.11.7）。

- GEO-Bench 上での QI-GEO 再現（issue #33、客観指標 + 主観 G-Eval）:

  ```sh
  set -a; . ./.env; set +a
  uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml
  # 設定検証のみ（API を呼ばない）:
  uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml --dry-run
  # 小規模確認（先頭 3 件など）: --limit 3
  uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml --limit 3
  ```

  費用の上限はトップレベル `budget_usd`（この設定は 15 USD）。累積の記録費用が上限を超えた時点で中止し、`manifest.json` に `error` と部分的な usage / 費用を残す。`--limit` と `--experiments-dir` は YAML を書き換えずに上書きできる（`docs/live-validation-protocol.md` §12.3）。

  2026-12-21 時点の結果（本実行 `20261221T150007Z-7c5b2dd1`、pilot `20261221T144021Z-a208da72`）:
  GEO-Bench test split 30 件（seed 42）× 12 optimizer × n=3、回答 1,170 本、主観 G-Eval
  は先頭 5 件。本実行の記録費用 4.16297625 USD（pilot 0.8646135 USD と合わせて
  5.02758975 USD、上限 15 USD/実行、`web_search` 不使用）。`qi_geo` は PAWC
  0.0866→0.1067（+0.0202、+23.3%、クエリ単位ブートストラップ 95% CI [-0.0038,
  +0.0510]）、`word_count_impression` 0.1214→0.1513（+0.0299）、`citation_rate`
  0.7222→0.7667（+4.44pt）、主観（7 観点平均、5 件）2.9905→3.0286（+0.0381、
  +1.27%、95% CI [-0.2095, +0.2286]）、PAWC WTR 0.60。論文の主張（PAWC +15.9%、
  主観 +17.6%、cited rate 0.657→0.726）とは点推定の方向が一致するが、CI は 0 を
  含み主観の大きさと WTR 0.70 は再現できなかった（**部分的一致・結論不能**）。
  QI-GEO は英語文書 30/30 件で段階 01〜08 を完走（編集適用 78・破棄 61、+17,857
  文字）。全 12 optimizer の表・派生指標・限界は `docs/reproduction-protocol.md`
  §8、要約は `docs/live-validation-protocol.md` §12。G-Eval は `subjective.enabled: true`
  と `subjective.max_items` でランナーから実行でき、pilot で見つかった parse の引用
  番号誤認と `max_tokens=16` 切れを実装側で修正した（プロンプト・評価基準は不変）。

- 主なコマンドには `Makefile` のショートカットがある（`make help`。`make verify` / `make doctor` / `make page URL=...` / `make page-live URL=...` / `make page-full URL=...` / `make h1` / `make h2-full` / `make geobench-dry` など）。API を使う target は `.env` の `OPENAI_API_KEY` だけを読んで渡す（値を表示しない）。

- 任意の URL を評価する汎用 CLI（`benchmarks/live/page_report.py`、設定 YAML 不要）:

  ```sh
  # 1) ページの基本情報だけを確認（ページ取得のみ。LLM・API は呼ばない）
  uv run python benchmarks/live/page_report.py --url https://example.com/page
  # 2) 生成AI検索での引用状況を測る（クエリ未指定なら QI-GEO が推定した検索意図を使う）
  set -a; . ./.env; set +a
  uv run python benchmarks/live/page_report.py --url https://example.com/page --live
  # 3) QI-GEO の情報ギャップと追記案も出す（段階 01〜08）
  uv run python benchmarks/live/page_report.py --url https://example.com/page --optimize
  # 実クエリ（GSC など）を渡して比較する。見出しベースラインは --heading-baseline で明示したときだけ
  uv run python benchmarks/live/page_report.py --url https://example.com/page --live \
    --queries path/to/queries.yaml --query "実際の検索語" --heading-baseline
  # 回答モデルに検索させるのを強制する（検索せず判定不能になるのを防ぐ。issue #36）
  uv run python benchmarks/live/page_report.py --url https://example.com/page --live --force-search
  # 推定検索意図（段階 05.5）とギャップ（段階 06〜07）の上限を既定（5 / 5）から変える（参考値。issue #53）
  uv run python benchmarks/live/page_report.py --url https://example.com/page --live --max-intents 8 --max-gaps 7
  # 設定と計画だけ表示（ネットワーク・API を呼ばない）
  uv run python benchmarks/live/page_report.py --url https://example.com/page --live --dry-run
  ```

  `--live` で `web_search` を呼ぶかどうかは回答モデルが決めるため、呼ばなかった回答（`web_search_calls` が 0）は引用の有無を判定できない（`--force-search` を付けると Responses API の `tool_choice` で web_search ツールを指定し、モデルの判断に任せず検索させる。既定では付けない。トップページでの実測 `20261222T120847Z-57c82447`: 5/5 回答が検索し、対象 URL 引用 0/5、0.105 USD）。レポートは「web_search を実行した回答」を表示し、対象 URL・同一サイトの引用率は web_search を実行した回答を分母にする（0 件なら「—」と注記）。`--live` のクエリは、渡さなければ QI-GEO の段階 05.5 が文書から推定した検索意図の `query`（文書の語を使った短い検索クエリ）を使う。古い診断（`intents` 無し）は従来の上位ギャップ概念にフォールバックする。`--query` / `--queries` を渡した場合はそれが計測対象になり、QI-GEO は走らない（`--optimize` を付けたときだけ走る）。見出し（`h2`〜`h6`）と JSON-LD FAQ からのクエリは `--heading-baseline` を明示したときだけ参考ベースラインとして加わり、レポートでは「見出し由来（参考値）」と表示する（H1 の実測では見出し由来は高く出やすい、protocol §11.8）。推定検索意図が実際のユーザー検索語と一致するかは未検証（H1 の LLM 判定は不支持、人手判定は評価者 1 名で実施し 41.2%・基準 50% 未満、protocol §11.11.7）で、`--live` の引用状況は「推定意図に対するもの」になる。

  `--max-intents`（既定 5）と `--max-gaps`（既定 5）は、段階 05.5 の推定検索意図と段階 06〜07 のギャップ（検出プロンプトとランキング）の上限を CLI から変える（issue #53。`parse_qi_geo_section({"max_intents": ..., "max_gaps": ...})` で optimizer に渡す）。**既定値は 5 / 5 のままで、既存の挙動と事前登録の評価を変えない**。既定以外の値で実行すると、dry-run の行・`page_manifest.json`（`max_intents`・`max_gaps`・`intent_truncation`）・`page_report.md`（§1 の行と「既定値以外の上限で実行」の注記。QI-GEO を実行しない `--live --query ...` では注記を出さない）に実効値が入り、事前登録の H1/H2 評価候補（上位 5 ギャップ、protocol §9.5.1）とは別の参考値であると明記される。差し替わるのは段階 05.5・06 のプロンプトの上限の数値（`Return at most N search intents.` / `Return at most N gaps.`）だけで、構成・既定の閾値・ガードレール・`max_tokens_per_call`（1024）は変えていない（上限を増やすと応答が `max_tokens_per_call` で切れることがある）。`--max-intents` が `--max-queries` より大きいときは `--live` のクエリが `--max-queries` で頭打ちになり、変換しなかった意図の件数を `intent_truncation` とレポート §3 に記録する。

  費用目安（`configs/pricing.yaml` の単価ベースの記録額）: QI-GEO 1 回（`--optimize` または「`--live` でクエリ未指定」）で約 0.1〜0.2 USD、`--live` は 1 クエリあたり約 0.02 USD（CBX ベースライン実測 17 クエリで 0.346 USD 換算、`web_search` $10 / 1k calls 込み）。上限は `--budget-usd`（既定 0.5 USD）で、累積の記録費用が超えた時点で中止し `page_manifest.json` に `error` と部分結果を残す。出力は `experiments/<run_id>/` の `page_manifest.json` / `page_results.jsonl` / `page_report.md`（`--optimize` 時は `optimized_document.txt`、QI-GEO 実行時は `qi_geo/` の診断）。ページ本文・回答・診断は `experiments/` にのみ保存し、コミットしない。

- `qi_geo:` 設定（`configs/live-cbx-qi-geo-h1.yaml`・`configs/live-cbx-qi-geo.yaml`・`configs/live-cbx-full-pool.yaml`）は `chunk_chars` 8000、`chunk_overlap_chars` 500、`max_expansion_terms` 20、`max_intents` 5、`max_gaps` 5、`max_edits` 5、`max_tokens_per_call` 1024、`kg_vocabulary_path` null、`preserve_numbers` true、`preserve_citations` true、`require_claim_check` true、`diagnostics` true（`benchmarks/qi_geo_config.py` で検証、未知キーは拒否）。`benchmarks/runner.py` と `benchmarks/live/pool_runner.py` の両方が受け付ける。診断は `experiments/<run_id>/qi_geo/` にのみ書き、コミットしない。トップレベルの任意キー `review_file`（`configs/live-cbx-qi-geo.yaml`・`configs/live-cbx-full-pool.yaml`・`configs/live-cbx-qi-geo-h1.yaml` にコメント例）を指定すると、承認済みの保護セクション編集を反映してから測る（前述の issue #32 の箇条、protocol §11.10.9）。

- 出力先: `experiments/<run_id>/`（`.gitignore` 対象）。ベースラインは `live_manifest.json` / `live_results.jsonl` / `report.md`、固定プール比較は `manifest.json` / `results.jsonl` / `report.md` / `optimized_documents/`、保護セクションのレビューは `qi_geo_review.yaml` / `cbx_candidate_<run_id>.txt`、H1 人手判定は `qi_geo_h1_human_r<reviewer>.csv` / `qi_geo_h1_human_candidates.md` / `qi_geo_h1_human_score.json` / `qi_geo_h1_human_report.md`、汎用ページ評価は `page_manifest.json` / `page_results.jsonl` / `page_report.md`。`--dry-run` は API を呼ばず、`experiments/` にもファイルを作らない。
- 注意: 対象ページは本番サイトの公開記事であり、このリポジトリからは編集しない（本文の修正はサイト側の別リポジトリでコンテンツゲートを通す）。回答本文・取得した第三者ページ本文・GSC の生値・API キーはコミットしない（§10）。

公開後の効果測定手順（L2）は同書 §8、QI-GEO の接続設計は §9、実装・検証記録は §11（保護セクションのレビューは §11.10、H1 人手判定キットは §11.11）を参照。QI-GEO は `src/qigeo/optimizers/qi_geo/` に実装済みで、完了確認と費用合計・未実施事項は `documents/qi-geo-checklist.md` にある。本節の結果・手順はすべて `docs/live-validation-protocol.md` 第 7 版と整合させている。

## 13. リポジトリ構成と主要ドキュメント

```text
query-implied-geo-benchmark/
├── README.md
├── pyproject.toml / uv.lock / .python-version
├── THIRD_PARTY_NOTICES.md
├── configs/                    # default.yaml, smoke.yaml, real-smoke.yaml, geobench-qi-geo.yaml, live-cbx*.yaml, pricing.yaml, user-feedback-template.yaml
├── third_party/geo_optim/      # vendored 資産（Apache-2.0）, LICENSE, UPSTREAM.md
├── src/qigeo/                  # LLM クライアント・キャッシュ, optimizers（qi_geo/ に QI-GEO 段階 01〜08・05.5）, adapters, manifest
├── benchmarks/                 # datasets, evaluators, metrics, runner.py, qi_geo_config.py, live/（runner.py, pool_runner.py, qi_geo_h1.py, page_report.py など）
├── tools/verify_provenance.py  # vendored ファイルの SHA-256 検証
├── tools/check_docs_consistency.py  # ドキュメント整合チェック
├── tools/doctor.py        # オーナー向け一括確認（既定はオフライン・費用 0。--online で実 LLM 最小スモーク 1 回）
├── tests/                      # unit, integration
├── experiments/                # 実行結果・キャッシュ（.gitignore 対象、コミットしない）
├── documents/                  # plan.md, schedule.md, live-validation-checklist.md, qi-geo-checklist.md
└── docs/                       # 調査・ADR・実装計画・再現プロトコル・DoD チェック
```

主要ドキュメント:

- [documents/plan.md](documents/plan.md) — 統合計画（§12 Definition of Done）
- [documents/schedule.md](documents/schedule.md) — 実装スケジュール（E1〜E21、QI-GEO 実装 Q1〜Q6、次期検証 R1〜R6、恒久対応 S1〜S5、決定事項 U1〜U11）
- [docs/upstream-audit.md](docs/upstream-audit.md) — Phase 0 上流調査レポート
- [docs/adr/0001-upstream-integration.md](docs/adr/0001-upstream-integration.md) — 統合方式の ADR（選択的 Vendoring + Adapter）
- [docs/upstream-integration.md](docs/upstream-integration.md) — 上流統合の判定・除外ファイル・vendored ファイル一覧
- [docs/implementation-plan.md](docs/implementation-plan.md) — 実装計画（T2-1〜T6-4、§11 DoD 対応表）
- [docs/reproduction-protocol.md](docs/reproduction-protocol.md) — 再現実験プロトコル（実行手順・実測記録・再現性検証）
- [AGENTS.md](AGENTS.md) — このリポジトリの目的（GEO / QI-GEO）・現在の状況・作業記録・運用ルール
- [docs/live-validation-protocol.md](docs/live-validation-protocol.md) — ライブ検証プロトコル（CBX ページのベースライン計測・固定プール比較・公開後 L2 設計・QI-GEO 接続設計・QI-GEO 実装/検証記録 §11）
- [docs/cli-guide.md](docs/cli-guide.md) — CLI ガイド（全コマンドの入力・出力・保存先・費用・終了コード）
- [docs/user-feedback.md](docs/user-feedback.md) — ユーザーフィードバックの手順と形式（issue #40・protocol §13.5。`configs/user-feedback-template.yaml`・`configs/user-feedback-example.yaml`・`benchmarks/live/user_feedback.py`）
- [skills/qigeo-page-review/SKILL.md](skills/qigeo-page-review/SKILL.md) — ユーザーの AI エージェント向けのスキル（ページ評価・フィードバックの記入。使い方は [skills/README.md](skills/README.md)）
- [docs/owner-runbook.md](docs/owner-runbook.md) — オーナー向けランブック（オフライン確認・費用の安い順の実測メニュー・人手レビュー/H1 人手判定・結果の読み方・トラブル対処）
- [documents/live-validation-checklist.md](documents/live-validation-checklist.md) — ライブ検証（issue #1〜#7）の完了状況・実測値・未実施事項・混入チェック
- [documents/qi-geo-checklist.md](documents/qi-geo-checklist.md) — QI-GEO 実装フェーズ（issue #8〜#13・#15・#16、トラッキング #14）、次期検証（issue #17〜#22、トラッキング #23）、恒久対応フェーズ（issue #30〜#34、トラッキング #35）の完了状況・根拠・費用合計（7.58959575 USD）・未実施事項・混入チェック
- [docs/real-smoke-cost-estimate.md](docs/real-smoke-cost-estimate.md) — 実 LLM 最小スモークの費用見積りと実測
- [docs/dod-checklist.md](docs/dod-checklist.md) — Definition of Done 15 項目の達成状況と根拠
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) — 第三者帰属表示
- [third_party/geo_optim/UPSTREAM.md](third_party/geo_optim/UPSTREAM.md) — vendored ファイルの SHA-256・変更履歴

## 14. 実装上の差異・制約

### 14.1 上流との統合方式

選択的 Vendoring + Adapter を採用している。上流（GEO-optim/GEO、コミット `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888`）から取り込んだのは、手法プロンプト 9 件、客観指標 6 関数、G-Eval プロンプト 7 件、回答プロンプト、system プロンプト、LICENSE のみである（このほか、抽出内容の照合・AST 検証用に参照コピー 3 ファイルを無改変で保持し、実行時には import しない）。検索パイプライン（`search_try.py`）、旧 OpenAI SDK 呼び出し、`run_geo.py`、Gradio アプリ（`GEO-Bench/leaderboard/`）、紹介サイト（`docs/`）は除外している。詳細は `docs/upstream-integration.md` と `third_party/geo_optim/UPSTREAM.md` を参照。

### 14.2 論文準拠 `paper` モードと上流互換 `legacy_upstream` モード

- `benchmarks/metrics/objective.py` は、論文式 (2)(3) に基づく `paper` モード（既定）と、vendored 関数を用いる上流互換の `legacy_upstream` モードを並存させている。
- 両モードの違いと位置づけは `docs/implementation-plan.md` T4-4 と `docs/upstream-integration.md` を参照。数値例は `docs/implementation-plan.md` T4-4、`docs/upstream-audit.md` §7.3、`docs/reproduction-protocol.md` §2.5 にある。
- 語数定義（`word_count_definition`: `all_tokens` / `length_ge_3`）と `pos_index_base`（0 / 1）は設定で切替可能（`configs/default.yaml`）。
- `legacy_upstream` の値は「上流挙動の記録であり正しさの主張ではない」。論文準拠の結果と混同しないこと。

### 14.3 上流実装・原論文との主な差異

- C9: 上流 `summarize_text_identity` の 8,000 文字切り詰めは行わない（論文は「全文を与える」）。
- C10: 上流 `clean_source_gpt35` による GPT-3.5 整形は行わず、データセットの `cleaned_text` をそのまま使用する。
- C11: 温度は既定 `0.7`（論文準拠、設定可）。上流は `temperature=0.5` などをハードコードしていた。
- 引用抽出: 修正版は `[1]`、`[2][3]` に加え `[1, 2, 3]` 形式も認識する。`[0]` や範囲外の引用番号は不正引用として `invalid_citations` に記録し、評価から無視する。
- 主観指標（G-Eval）: `benchmarks/metrics/subjective.py` で再実装し、既定で無効（`subjective.enabled: false`）。issue #33 で `benchmarks/runner.py` が `subjective.enabled: true` を受け付け、対象文書（`target_index`）を 7 観点 × `n` 回答 × 2 条件（baseline / optimized）で採点するようにした。費用と時間を抑えるため、評価する item は `subjective.max_items` で先頭 N 件に限定できる（`configs/geobench-qi-geo.yaml` は 5 件。`null` なら全件）。主観の派生指標は `results.jsonl` の `derived_metrics`（`metric: "subjective"`）に記録する。
- QI-GEO: `src/qigeo/optimizers/qi_geo/` に段階 01〜08 と 05.5（ブロック抽出、共参照解決、関係抽出、KG 対応付け、1 ホップ拡張、検索意図推論、情報ギャップ検出、ランキング、追記型局所編集）とガードレール・診断を実装済み（issue #8〜#10・#15・#16）。論文に実装仕様がない部分は `docs/live-validation-protocol.md` §9 の実装仮説として docstring に明記する。既定値は `qi_geo:` の 11 キー + `diagnostics: true`（同 §9.3）。H1 は LLM 判定で不支持（主クエリ 3 回・言い換え 1 回、人手判定は実施・回収待ち）、H2 は固定プール・パイロット（#12）で結論不能、本実験（#19、17 クエリ × 12 optimizer、9 評価クエリ・回答 324 本）では `qi_geo` が `identity` 比 `pawc` -0.0304（95% CI は 0 を含む）で改善の証拠なし（結論不能）で、記録は同 §11（本実験は §11.9）・`documents/qi-geo-checklist.md`。保護セクションの提案は自動採用せず、人手レビュー（#20、同 §11.10）を経て承認分だけを候補文書に適用する。評価用クエリは最適化に渡さない。
- 評価用クエリのデータリーク防止: `OptimizationContext` に `query` フィールドを持たせず、`Optimizer.optimize(document, context)` に評価用クエリを渡さない構造にしている。
- その他の改修（旧 OpenAI SDK から `LLMClient` への置換、モデル名の設定化、JSONL + SHA-256 キャッシュ、manifest 記録など）は `docs/implementation-plan.md` §3（C1〜C11）を参照。

### 14.4 その他の制約・注記

- データセット（GEO-Bench）は CC BY-SA 4.0。内容はリポジトリに含めず、再配布しない（`THIRD_PARTY_NOTICES.md`、`documents/schedule.md` U3 / U10）。テストフィクスチャは自作の合成データのみ。
- `third_party/` は Apache-2.0。帰属表示と変更履歴は `THIRD_PARTY_NOTICES.md` と `third_party/geo_optim/UPSTREAM.md` に記録している（上流 LICENSE の著作権者行は未記入テンプレートのため、git 履歴と BibTeX を根拠に著者を記載）。
- 既定の評価モデルは `configs/real-smoke.yaml` の `gpt-5.4-mini`。`configs/pricing.yaml` の単価はサンプル値であり、実行前に提供元の価格ページで確認すること（要確認）。
- `web_search` 追加課金: GA `web_search` は **$10 / 1k calls + search content tokens（モデル単価）**、確認日 2026-12-21 UTC（`docs/live-validation-protocol.md` §6.7）。`gpt-5.4-mini` 固有の web_search 料率は公式表に無いため $10 / 1k calls を前提値として `configs/pricing.yaml` に置き、#17 以降の run は呼び出し回数 (`web_search_calls`) と `web_search_cost_usd` を manifest / results に記録する。#17 以前の run（ライブ検証・QI-GEO フェーズ）の記録額はトークン単価のみで、追加課金は §6.7 の換算表（旧 run で約 +0.42 USD）で補足した。実請求額は未確認。
- 初回コミット前のリポジトリでは `manifest.json` の `git_sha` が `null`、`dirty` が `true` になる（初回コミット後は 40 桁のコミット SHA が記録される）。
- README §5 の Mention Rate / Factual Accuracy / Semantic Preservation は今回のスコープ外（U11）。
- 実 LLM（`temperature: 0.7`）の結果は再実行で完全一致しない。再現性の詳細は `docs/reproduction-protocol.md` §5・§7 を参照。
- QI-GEO のガードレール（数値・引用の創作禁止、局所性、保護セクションの自動採用なし、主張保持チェック）は既定で有効。保護セクションに当たる編集提案は自動採用せず `review_required` を立て、人手レビューで 2 名が `approve` した追記だけを候補文書に適用する（`benchmarks/live/qi_geo_review.py`、`docs/live-validation-protocol.md` §9.6・§11.10）。候補文書は `experiments/` 配下にのみ書き、本番記事への反映はサイト側のコンテンツゲートを通す。
