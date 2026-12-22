# 再現実験プロトコル

| 項目 | 値 |
|---|---|
| 文書ステータス | 最終版（E21 / `docs/implementation-plan.md` T6-4 完了。E19 / E20 の実測値を保持し、issue #33 の GEO-Bench QI-GEO 再現実験（§8）を追記） |
| 作成日 | 2026-12-20（E19 初版）、2026-12-20（E20 追記、UTC）、2026-12-20（E21 最終整合）、2026-12-21（issue #33 追記） |
| 対象設定 | `configs/real-smoke.yaml`（実 LLM 最小スモーク）、`configs/smoke.yaml`（Fake LLM）、`configs/geobench-qi-geo.yaml`（GEO-Bench QI-GEO 再現、issue #33） |
| 実 API 実行状況 | **実行済み（2026-12-20）**: E19 実 LLM 最小スモーク成功（`run_id: 20261220T155222Z-37b30cd1`、`cost_usd: 0.0282645`、`error` なし）。E20 実 LLM 再現性検証 2 回（`run_id: 20261220T160029Z-8e460ee7` / `20261220T160051Z-0aaf8cc0`）とキャッシュ再実行（`run_id: 20261220T160112Z-266986ef`、費用 0）。**issue #33（2026-12-21）**: GEO-Bench pilot `run_id: 20261221T144021Z-a208da72`（limit 3、`cost_usd: 0.8646135`）と本実行 `run_id: 20261221T150007Z-7c5b2dd1`（limit 30、`cost_usd: 4.16297625`、`error` なし）。実測値は §6・§7・§8 |
| 関連文書 | `README.md` §11〜§14 / `documents/plan.md` §8, §10 / `docs/implementation-plan.md` §4.3, T6-2, T6-3, T6-4 / `docs/real-smoke-cost-estimate.md` / `docs/upstream-audit.md` / `docs/dod-checklist.md` / `docs/live-validation-protocol.md` §12 |

---

## 1. 目的と範囲

本プロトコルは、`query-implied-geo-benchmark` の Phase 6 パイプライン（GEO-Bench の読み込み→
未最適化回答生成→既存 GEO 最適化→最適化後回答生成→引用抽出→指標算出→比較→保存）を
再実行するための実験条件と手順を定める。

- 本書は E19（実 LLM 最小スモーク）の初版に、E20（T6-3）の再現性検証結果を追記し、
  E21（T6-4）で `README.md` §11〜§14 との最終整合を完了した最終版である。E19 の実測値は §6 に
  保持し、E20 の検証結果は §7 に記録する。セットアップと実行方法の概要は `README.md` を参照。
- 実 LLM 最小スモークは 2026-12-20 に成功した。認証情報は環境変数 `OPENAI_API_KEY`
  からのみ読み込み、値はログ・文書・結果に記録していない。E20 の実 LLM 実行も同じ扱いで、
  認証情報は一時的なシェル環境変数経由でのみ渡し、値は記録していない。実測値は §6・§7 に
  記録する。

---

## 2. 実験条件

### 2.1 データセット

| 項目 | 値 |
|---|---|
| データセット | `GEO-Optim/geo-bench`（Hugging Face） |
| split / config | `test`（`sources` 列を持つのは test split のみ） |
| revision（固定） | `d60a5051227ab4b7e8f63429a3d25a574a827f9f` |
| 最小スモークの選択 | `limit: 1`、`seed: 42` → `item_id: "test:776"`（row 776、sources 5 件、`target_index: 0`） |
| 取得方法 | `datasets.load_dataset("GEO-Optim/geo-bench", "test", revision=..., split="test")`。初回は約 87.6 MB のダウンロード。以降はローカル HF キャッシュを利用 |
| データの取り扱い | CC BY-SA 4.0。内容はリポジトリにコミットしない（`experiments/` は `.gitignore` 対象）。研究目的のローカル利用のみ（`documents/schedule.md` U3 / U10） |

### 2.2 上流実装（プロヴェナンス）

| 項目 | 値 |
|---|---|
| 上流リポジトリ | https://github.com/GEO-optim/GEO |
| 上流コミット（固定） | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` |
| vendored ファイル | `third_party/geo_optim/` 配下（SHA-256 は `third_party/geo_optim/UPSTREAM.md`） |
| 検証コマンド | `uv run python tools/verify_provenance.py`（exit 0 であること） |

### 2.3 LLM・生成設定

| 項目 | `configs/real-smoke.yaml` | `configs/smoke.yaml` |
|---|---|---|
| `llm.provider` | `openai_compatible` | `fake` |
| `model` | `gpt-5.4-mini`（API 応答は `gpt-5.4-mini-2026-03-17` に解決。実行環境のエンドポイントで利用可能なモデル名に変更する） | `example-model` |
| `llm.base_url` | `null`（環境変数 `OPENAI_BASE_URL`、未設定なら SDK 既定値） | `null` |
| `llm.max_tokens_param` | `auto`（`max_completion_tokens` で送り、400 が両フィールド名を挙げた場合のみ `max_tokens` に 1 回フォールバック。`max_completion_tokens` / `max_tokens` の明示指定も可） | 未指定（既定の `auto`） |
| `temperature` | `0.7` | `0.7` |
| `n` | `5`（回答生成 1 回につき 5 本） | `5` |
| `max_tokens` | `1024`（回答生成）／最適化は `3192`（実装固定） | 同左 |
| `seed` | `42`（データセット選択と `OptimizationContext.seed`） | `42` |
| `optimizers` | `identity`, `original_geo_statistics_addition` | 同左 |
| `cache` | `enabled: true`、`path: null` → `experiments/.cache/llm_cache.jsonl` | 同左 |
| `pricing_path` | `configs/pricing.yaml` | 同左 |
| `experiments_dir` | `experiments` | 同左 |

モデルを変更する場合は `configs/real-smoke.yaml` の `model` と `configs/pricing.yaml` の
単価エントリを同じ名前で更新する。単価未登録のまま課金トークンが発生すると、
`manifest.json` と `results.jsonl` の `cost_usd` は `null` になる（警告あり）。
API が日付付きスナップショット名を返す場合は、そのスナップショット名の単価キーも必要になる
（本実行では `gpt-5.4-mini` と `gpt-5.4-mini-2026-03-17` の両方を登録）。

実実行では、当初のサンプル `gpt-6-luna` が `max_tokens` と `temperature: 0.7` を
拒否したため、両方に対応する `gpt-5.4-mini` に変更した（§6 の試行履歴）。

E19・E20 の実行で API 応答のモデル名は `gpt-5.4-mini-2026-03-17` に解決された。
`configs/real-smoke.yaml` の `cache` は `enabled: true` / `path: null` だが、E20 の
独立サンプリング検証では一時ディレクトリの設定コピーで `cache.enabled: false` または
実行ごとに別の一時キャッシュパスを指定した（§7.2）。キャッシュの設定は `manifest.json` の
`config` に記録されるが、ヒットしたかどうかは `usage_total` / `cost_usd` で判断する（§5）。

### 2.4 最適化手法

| オプティマイザ名 | 内容 | LLM 呼び出し |
|---|---|---|
| `identity` | 最適化なし（baseline の文書をそのまま使う） | 0 回 |
| `original_geo_statistics_addition` | 上流 GEO 9 手法のうち `statistics_addition`。対象文書のみを入力し（評価用クエリは渡さない）、`n=1`・`max_tokens=3192` で書き換える | 1 回 |

`OptimizationContext` に評価クエリは含まれない（データリーク防止、T5-1）。
上流プロンプトは `third_party/geo_optim/prompts/geo_methods/statistics_addition.txt`、
システムプロンプトは `third_party/geo_optim/prompts/geo_methods_system_prompt.txt`。

### 2.5 評価指標の定義（`paper` と `legacy_upstream` の区別）

最小スモークの設定は `metrics.objective_mode: paper`、`pos_index_base: 0`、
`word_count_definition: all_tokens`、`subjective.enabled: false`。

| 指標 | `paper`（既定・論文準拠） | `legacy_upstream`（上流互換の記録） |
|---|---|---|
| 引用抽出 | `benchmarks/evaluators/citation.py` の修正版。`[1]`、`[2][3]`、`[1, 2, 3]` を認識。`[0]` と範囲外番号は無効として `invalid_citations` に記録し、評価から無視 | vendored `extract_citations_new`。`[1, 2, 3]` を認識せず、引用 `0` を末尾要素に加算する上流の挙動をそのまま記録 |
| Citation Rate（T4-8） | 5 本の回答のうち、対象文書（`target_index + 1` の引用番号）を有効な引用として 1 文以上で引用した回答の割合。`results.jsonl` の `evaluation`/`comparison` の `citation_rate` | 同左の定義で、修正版引用抽出を使う |
| Word Count Impression（Imp_wc、論文式 (2)） | 回答の各文のトークン数を、その文が引用する有効文書数で等分して対象文書に帰属させ、回答全体の文トークン数で正規化。引用なしの回答は 0（一様分布にしない）。`|s|` は `nltk.word_tokenize` の全トークン数（`all_tokens`） | vendored `impression_word_count_simple`。`|s|` は 3 文字以上の語のみ、引用なしは一様分布、パーサも上流版。`word_count_definition` は効かない |
| PAWC（Imp_pwc、論文式 (3)） | 上記に位置減衰 `exp(-pos(s) / |S|)` を掛ける。`pos` は 0 始まり（`pos_index_base: 0`）。`|S| = 1` のとき減衰なし | vendored `impression_wordpos_count_simple`。上流の 0 始まり・`|S| > 1` のとき分母 `|S| - 1` の挙動をそのまま記録 |
| Subjective Score（G-Eval） | 既定で無効（`subjective.enabled: false`）。`subjective.enabled: true` で `benchmarks/runner.py` が対象文書（`target_index`）を 7 観点 × `n` 回答 × 2 条件で採点し、`subjective.max_items` で先頭 N 件に限定できる（issue #33。§8） | 同左 |
| 派生指標 | `Δv_i = v(D', q_i) − v(D, q_i)`、Mean Gain = `(1/m) Σ Δv_i`、WTR = `(1/m) Σ I(Δv_i ≥ 0)`、WCP = `min_i Δv_i`、DR = `(1/m) Σ min(0, Δv_i)^2`（IF-GEO 式(1)(2)(6)(7)(8)）。m=1 の最小スモークでは 1 クエリの差分そのものから算出され、統計的な意味は持たない | 同左（`paper` / `legacy_upstream` の各指標値に対して算出） |
| Execution Cost / Time | 実際のプロバイダ呼び出しの usage を `configs/pricing.yaml` で USD 換算。キャッシュヒットは 0 扱い。`wall_time_sec` を記録 | 同左 |

`paper` モードの `nltk.word_tokenize` は `punkt_tab`（英語）を必要とする。未取得の場合は
以下の一度だけ実行する（エラー時は実装が導入手順を表示する）:

```sh
uv run python -c "import nltk; nltk.download('punkt_tab')"
```

`legacy_upstream` の値は「上流挙動の記録であり正しさの主張ではない」。論文準拠の結果と
混同しないこと（`docs/upstream-audit.md` §7、`docs/implementation-plan.md` §3）。

### 2.6 ソフトウェア環境

| 項目 | 値（E19 / E20 実行時） |
|---|---|
| Python | 3.12.13（`.python-version` の 3.12、`pyproject.toml` の `requires-python = ">=3.12,<3.13"`） |
| パッケージ管理 | `uv` 0.12.8。`uv sync --locked` / `uv run` は `uv.lock` の固定バージョンを使う |
| `uv.lock` の SHA-256 | `92ec7f745d6fc62522bcd4b2a70675a90b94ad29543141b3cfef6c205d6603e8`（`manifest.json` の `uv_lock_sha256` と照合） |
| 主要依存（`uv.lock` 固定） | `nltk` 3.10.4、`datasets` 5.2.0、`openai` 3.74.1、`pyyaml` 6.0.5、`numpy` 2.5.5、`pytest` 9.2.0、`ruff` 0.17.8 |
| NLTK データ | `punkt_tab`（英語）。`paper` モードの `nltk.word_tokenize` に必要。未取得なら `uv run python -c "import nltk; nltk.download('punkt_tab')"` を一度実行する（§2.5） |
| GEO-Bench の取得 | 初回は約 87.6 MB のダウンロード。以降はローカル HF キャッシュを利用（`HF_HUB_OFFLINE=1` / `HF_DATASETS_OFFLINE=1` でオフライン読み込み可） |
| 実行環境 | E19 / E20 は macOS（arm64）で実行。環境固有値は `manifest.json` の `python_version` / `uv_lock_sha256` に記録される |

`uv.lock` のバージョンが異なると依存（特に `nltk` / `datasets`）の挙動が変わり得るため、
再現時は `manifest.json` の `uv_lock_sha256` を照合する。`nltk` の `punkt_tab` が未取得の
環境では、先に上記コマンドで取得する。

### 2.7 記録される実験条件

実行ごとに `experiments/<run_id>/manifest.json` が保存され、次の項目を含む
（`src/qigeo/manifest.py` の `MANIFEST_FIELDS`）:

`run_id`、`started_at`、`finished_at`、`git_sha`、`dirty`、`python_version`、
`uv_lock_sha256`、`upstream_commit`、`dataset_id`、`dataset_revision`、`config`
（実効設定全体）、`model`、`temperature`、`n`、`seed`、`usage_total`、`cost_usd`、
`wall_time_sec`。失敗時のみ `error`（`"<ExceptionType>: <message>"`）が追加される。

補足: 初回コミット前のリポジトリでは `git_sha` は `null`、`dirty` は `true` になる。
再現時は `git_sha` / `dirty` / `uv_lock_sha256` / `dataset_revision` / `upstream_commit`
と `config` を照合する。

---

## 3. 実行手順（実 LLM 最小スモーク）

### 3.1 前提

- Python 3.12（`uv` が `.python-version` と `uv.lock` に従って用意する）
- GEO-Bench の初回取得のためのネットワーク、またはローカル HF キャッシュ
- OpenAI 互換 API の認証情報と、必要ならエンドポイント URL

### 3.2 環境変数

認証情報は**ファイルに書かず**、シェルの環境変数で渡す（`.env` は `.gitignore` 対象）:

```sh
export OPENAI_API_KEY="..."
# OpenAI 以外の OpenAI 互換エンドポイントを使う場合のみ:
export OPENAI_BASE_URL="https://<host>/v1"
```

`configs/real-smoke.yaml` の `llm.base_url: null` は `OPENAI_BASE_URL`、未設定なら
SDK 既定値を使う。`OPENAI_API_KEY` が空または未設定の場合、クライアント生成時に
`MissingApiKeyError` となり、API は呼ばれない。

### 3.3 依存関係の同期と検証

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run python tools/verify_provenance.py
```

### 3.4 モデルと単価の確認

1. `configs/real-smoke.yaml` の `model` が実行環境のエンドポイントで利用可能か確認する。
   異なる場合は差し替える。
2. `configs/pricing.yaml` の同名エントリの単価を提供元の価格ページで確認し、必要なら更新する。
   登録値はサンプル / 要確認である。
3. 想定費用は `docs/real-smoke-cost-estimate.md` を参照（1 回あたり約 $0.023〜$0.122、
   典型的には約 $0.032。実測は $0.02826）。

### 3.5 実行

```sh
uv run python benchmarks/runner.py --config configs/real-smoke.yaml
```

成功時は標準出力に `run_id=<...> manifest=experiments/<run_id>/manifest.json results=experiments/<run_id>/results.jsonl` が表示され、exit 0 で終了する。

独立した新しいサンプリングを得たい場合は、キャッシュを無効化（`cache.enabled: false`）するか、
実行ごとに別の `cache.path` を指定する（§7.2・§7.3）。同じ設定・同じキャッシュで再実行すると、
保存済みの応答が再利用され、プロバイダ呼び出しは 0 回になる。

### 3.6 結果の見方

- `experiments/<run_id>/manifest.json`: 実験条件の正本。`model`、`temperature`、`n`、
  `seed`、`dataset_revision`、`upstream_commit`、`config`、`usage_total`、`cost_usd`、
  `wall_time_sec`、`error`（失敗時）を確認する。実費用は `cost_usd`、リクエスト全体の
  トークン数は `usage_total`（`prompt_tokens` / `completion_tokens` / `total_tokens`）。
- `experiments/<run_id>/results.jsonl`: 1 行 1 JSON。`step` は Phase 6 の 1〜8 に対応する。

  | step | `type` | 内容 |
  |---|---|---|
  | 1 | `dataset` | データセット ID / revision / split / limit / seed / item 数 |
  | 2 | `baseline_answers` | 未最適化の回答 5 本、usage、cost_usd、wall_time_sec |
  | 3 | `optimized_document` | optimizer ごとの最適化前後テキスト、changed、usage、cost_usd、wall_time_sec |
  | 4 | `optimized_answers` | 最適化後の回答 5 本、usage、cost_usd、wall_time_sec |
  | 5 | `citations` | 文ごとの引用と不正引用（baseline / optimized） |
  | 6 | `evaluation` | 対象文書の citation_rate / word_count_impression / pawc（baseline / optimized） |
  | 7 | `comparison` | 差分とクエリ単位の usage / cost / wall_time（baseline の値も含む） |
  | 7 | `derived_metrics` | optimizer × 指標ごとの mean_gain / win_tie_rate / worst_case_performance / downside_risk |
  | 8 | `summary` | 全体の usage_total / cost_usd / wall_time_sec / optimizers / item_count |

  確認例:

  ```sh
  jq '{run_id, model, cost_usd, usage_total, error}' experiments/<run_id>/manifest.json
  jq -c 'select(.step == 8)' experiments/<run_id>/results.jsonl
  jq -c 'select(.type == "evaluation" and .optimizer == "original_geo_statistics_addition")' \
    experiments/<run_id>/results.jsonl
  ```

### 3.7 失敗時

例外が起きても `experiments/<run_id>/manifest.json` は `error` フィールド付きで保存され、
途中までの `results.jsonl` は保持される。標準エラーに `runner error: ...` が表示され、
exit 1 になる。`manifest.json` の `error` と `usage_total` / `cost_usd` を確認し、
キー・モデル名・エンドポイント・レート制限（429 は最大 3 回リトライ）を切り分ける。

### 3.8 後片付けとキャッシュの扱い

- `experiments/` は `.gitignore` 対象。結果（データセット由来の本文を含む）はコミットしない。
- LLM キャッシュは `experiments/.cache/llm_cache.jsonl`（`cache.path: null` のとき）。
  キャッシュキーは `provider`・`model`・`prompt`・`system`・`temperature`・`n`・`max_tokens`
  の SHA-256。同一リクエストの再実行はキャッシュヒットし、プロバイダ呼び出し・費用ともに
  0 になる。
- ランのディレクトリ（`experiments/<run_id>/`）を削除してもキャッシュは残る。
  新しいサンプリングを取得したい場合はキャッシュファイルを削除するか、設定で
  `cache.enabled: false` にする。再現実行で同じ応答を返したい場合はキャッシュを保持する。
- キャッシュや結果には機密（API キー）は含まれないが、プロンプトと応答（GEO-Bench 内容を
  含む）が入るため、外部共有しない。

---

## 4. Fake LLM での再現手順（無料・オフライン）

決定的な `FakeLLMClient` を使う `configs/smoke.yaml` は、API キー不要・費用 0 で同じ
パイプラインを再現できる。

```sh
uv run python benchmarks/runner.py --config configs/smoke.yaml
```

- 初回のみ GEO-Bench の取得（またはローカル HF キャッシュの利用）が必要。データセットが
  ローカルに無い場合、結合テスト `tests/integration/test_smoke.py` は該当テストをスキップする。
- `FakeLLMClient` はプロンプトの SHA-256 から決定的に出力を生成し、usage は 0
  （`cost_usd: 0.0`）。同一設定で 2 回実行すると、`run_id` と時刻系フィールドを除いて
  `manifest.json` と `results.jsonl` が完全一致する（E18 で検証、E20 で再検証。除外フィールドは
  §7.1）。
- テスト実行: `uv run pytest -q tests/integration/test_smoke.py`（ネットワークアクセスは
  テスト内でブロックされる。E20 再実行時は 5 passed）。
- テストや検証では `experiments_dir` を一時ディレクトリに差し替え、リポジトリ内に
  `experiments/` の成果物を残さない。

---

## 5. 実 LLM での再現性の注意

- `temperature: 0.7`（論文準拠、設定可能）のため、同じ manifest とキャッシュなしで
  再実行しても回答テキストと指標は**完全一致しない**。完全一致を期待するのは Fake LLM と、
  同一キャッシュヒット時の応答再生のみである。E20 の 2 回実行でも不一致と分散を確認した（§7.2）。
- 実 LLM の再実行では、`manifest.json` の `model`、`temperature`、`n`、`seed`、
  `dataset_revision`、`upstream_commit`、`config` を揃える。E20 では `config` のうち
  `experiments_dir` と `cache` の設定を一時ディレクトリ・独立サンプリング用に変えた
  （評価条件の比較に使うのは上記の共通項目）。
- キャッシュ（既定 `experiments/.cache/llm_cache.jsonl`）が残っている場合、同じリクエストは
  記録済みの応答を再利用し、プロバイダ呼び出し・usage・費用は 0 になる。キャッシュの設定
  （`cache.enabled` / `cache.path`）は `manifest.json` の `config` に記録されるが、
  ヒットしたかどうか自体は記録されない。ヒット時は `usage_total` が 0、`cost_usd` が 0.0 に
  なるため、再現レポートにはキャッシュを保持したか削除・無効化したかを明記する。
- `cache.enabled: false` で実行すると、`identity`（最適化なし）の最適化後回答も
  再サンプリングされる。`temperature > 0` では同じプロンプトでも回答が変わるため、
  baseline と `identity` の回答が一致しなくなる。E20 の Run 2 ではこの影響で API 呼び出しが
  4 回になり、費用も Run 1（3 回）より大きくなった（§7.2）。1 回の実行内で baseline と
  `identity` を同じ回答に揃えたい場合はキャッシュを有効にし、独立な反復を取る場合は
  実行ごとに別のキャッシュパスを使うか `cache.enabled: false` にする。
- プロバイダーのモデルスナップショットが更新されると挙動が変わり得る。比較的正本は
  `manifest.json` に記録されたモデル名と `config` であり、必要なら日付付きスナップショット名を
  `model` に指定する。

---

## 6. 実行記録（E19）

### 6.1 最終実行（成功、2026-12-20）

| 項目 | 値 |
|---|---|
| 実 API 実行 | **成功**（exit 0、`error` なし） |
| `run_id` / `manifest.json` | `20261220T155222Z-37b30cd1` / `experiments/20261220T155222Z-37b30cd1/manifest.json` |
| `results.jsonl` | `experiments/20261220T155222Z-37b30cd1/results.jsonl`（19 レコード、step 1〜8） |
| `model`（設定 / API 応答） | `gpt-5.4-mini` / `gpt-5.4-mini-2026-03-17` |
| `temperature` / `n` / `seed` | `0.7` / `5` / `42` |
| `dataset_revision` / `upstream_commit` | `d60a5051227ab4b7e8f63429a3d25a574a827f9f` / `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` |
| `usage_total` | `prompt_tokens: 12,678`、`completion_tokens: 4,168`、`total_tokens: 16,846` |
| `cost_usd` | `0.0282645`（約 $0.0283） |
| `wall_time_sec` | `16.562` |
| `error` | なし |
| キャッシュ | `experiments/.cache/llm_cache.jsonl` に 3 エントリ（`cache.enabled: true`） |

処理別の実測（`results.jsonl`）:

| 処理 | API リクエスト | prompt tokens | completion tokens | cost_usd | wall_time_sec |
|---|---:|---:|---:|---:|---:|
| baseline 回答（n=5） | 1 | 5,535 | 1,245 | 0.00975 | 4.141 |
| 最適化 `original_geo_statistics_addition`（n=1） | 1 | 1,547 | 1,427 | 0.00758 | 6.853 |
| 最適化後回答（n=5） | 1 | 5,596 | 1,496 | 0.01093 | 3.882 |
| `identity` | 0 | 0 | 0 | 0.0 | 0.0 |
| **合計** | **3** | **12,678** | **4,168** | **0.02826** | **16.562** |

指標（`metrics.objective_mode: paper`、m=1 のため統計的意味はない参考値）:

| 指標 | baseline | optimized（`original_geo_statistics_addition`） |
|---|---:|---:|
| `citation_rate` | 1.0（5/5） | 1.0（5/5） |
| `word_count_impression` | 0.25685 | 0.16770 |
| `pawc` | 0.19177 | 0.11983 |

`identity` の差分・派生指標はすべて 0（WTR は 1.0）。

### 6.2 試行履歴（秘密情報は含まない）

| 実行 | モデル | 結果 | 備考 |
|---|---|---|---|
| `20261220T154646Z-5054b3fe` | `gpt-6-luna` | 失敗（HTTP 400） | `max_tokens` 非対応。`manifest.json` に `error` 記録、usage 0 / cost 0 |
| `20261220T155050Z-b446fa81` | `gpt-6-luna` | 失敗（HTTP 400） | `temperature: 0.7` 非対応（既定 1 のみ）。`manifest.json` に `error` 記録、usage 0 / cost 0 |
| `20261220T155139Z-847f0d1f` | `gpt-5.4-mini` | 成功（usage 12,195 / 3,059） | 応答モデル `gpt-5.4-mini-2026-03-17` の単価未登録で `cost_usd: null`（概算 $0.0229 を消費） |
| `20261220T155222Z-37b30cd1` | `gpt-5.4-mini` | **成功（最終記録）** | スナップショット単価を登録し、キャッシュ削除後に再実行。`cost_usd: 0.0282645` |

- 1 件目を受けて `OpenAICompatibleClient` に `max_tokens_param`（`auto` | `max_completion_tokens` | `max_tokens`）を追加し、既定 `auto` は `max_completion_tokens` で送り、400 が両フィールド名を挙げた場合のみ `max_tokens` に 1 回フォールバックするようにした。
- 2 件目を受けてモデルを `gpt-5.4-mini` に変更した（`temperature: 0.7` と `max_completion_tokens` に対応）。
- 3 件目は `pricing.yaml` にスナップショット名のキーが無く `cost_usd` が `null` になったため、単価キーを追加してキャッシュを削除し、4 件目を最終実行として記録した。
- `experiments/` は gitignore 対象のため、結果とマニフェストはコミットしない。認証情報（`OPENAI_API_KEY` の値）はマニフェスト・結果・本書のいずれにも含まれない。

---

## 7. 再現性検証（E20 / T6-3）

検証日: 2026-12-20（UTC）。E20 の実行はすべて一時ディレクトリを `experiments_dir` に
差し替え（キャッシュも一時パスまたは無効化）、リポジトリ内に `experiments/` の成果物を
残していない。認証情報は `OPENAI_API_KEY` 環境変数のみから渡し、値は記録していない。

### 7.1 Fake LLM（完全一致）

- 実行コマンド（既存テストの再実行）: `uv run pytest -q tests/integration/test_smoke.py`
  → **5 passed**（ネットワークアクセスをブロックし、`HF_HUB_OFFLINE=1` /
  `HF_DATASETS_OFFLINE=1` で実行。`test_smoke_fake_llm_two_runs_produce_identical_results`
  を含む）。
- 追加確認: `configs/smoke.yaml` を一時ディレクトリにコピーして `experiments_dir` を
  差し替え、`benchmarks.runner.main` を同一設定で 2 回実行した。
  - `run_id`: `20261220T155921Z-a55c3843`、`20261220T155927Z-c0861848`
  - 各 19 レコード（step 1〜8）、`usage_total` は 0、`cost_usd: 0.0`、`error` なし。
  - 正規化後の SHA-256 が一致: `manifest.json`
    `0d150b79dd7e544e97218dd28ac79ed873bd2294f266f5b196f52b318af81117`、
    `results.jsonl`
    `7f2be5a1c306302c6b4b7373a1ec76d1ee93e2e06ca664090880ee189a6b44cb`。
  - `configs/smoke.yaml` はキャッシュ有効（`cache.enabled: true`）のため 2 回目は
    キャッシュヒット（キャッシュ 3 エントリ）だが、`FakeLLMClient` は決定論的なので
    1 回目と同一の結果になる。

比較から除外したフィールド（`tests/integration/test_smoke.py` の `_VOLATILE_KEYS` と同じ）:

| ファイル | 除外フィールド | 備考 |
|---|---|---|
| `manifest.json` | `run_id`, `started_at`, `finished_at`, `wall_time_sec` | `baseline_wall_time_sec` は manifest に存在しない |
| `results.jsonl` | `run_id`（step 8 summary）, `wall_time_sec`（step 2/3/4/7/8）, `baseline_wall_time_sec`（step 7 comparison） | それ以外の回答・引用・指標・派生指標・usage/cost は完全一致 |

`FakeLLMClient` の回答は引用を含まないため、このスモークでの評価指標は baseline /
optimized とも `citation_rate: 0.0`、`word_count_impression: 0.0`、`pawc: 0.0` になる。
一致検証の対象はテキスト・引用・指標・設定・usage/cost のすべての非揮発フィールドである。

### 7.2 実 LLM（temperature 0.7、完全一致しない）

`configs/real-smoke.yaml`（`model: gpt-5.4-mini`、API 応答 `gpt-5.4-mini-2026-03-17`、
`temperature: 0.7`、`n: 5`、`max_tokens: 1024`、`seed: 42`、`limit: 1`、データセット
revision `d60a5051227ab4b7e8f63429a3d25a574a827f9f`、上流コミット
`c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888`、`metrics.objective_mode: paper`、
`pos_index_base: 0`、`word_count_definition: all_tokens`、optimizers: `identity` と
`original_geo_statistics_addition`）を、独立した 2 回のサンプリングで実行した。

独立サンプリングの手順（§3.2 の環境変数設定後、リポジトリルートで実行）:

1. `configs/real-smoke.yaml` を一時ディレクトリにコピーし、`experiments_dir` を一時ディレクトリに差し替える。
2. 1 回目は `cache.enabled: true` のまま `cache.path` を新しい一時ファイルにする（事前エントリなし）。
3. 2 回目は `cache.enabled: false` にする（または別の新しい一時 `cache.path` を指定する）。
4. 各回を `uv run python benchmarks/runner.py --config <コピー>` で実行する。
   ローカル HF キャッシュを使う場合は `HF_HUB_OFFLINE=1` / `HF_DATASETS_OFFLINE=1` を付ける。

| 項目 | Run 1 | Run 2 |
|---|---|---|
| 目的 | 独立サンプリング 1 回目 | 独立サンプリング 2 回目 |
| `experiments_dir` | 一時ディレクトリ（リポジトリ外） | 一時ディレクトリ（リポジトリ外） |
| キャッシュ | 有効（新規の一時 `cache.path`、事前エントリなし） | 無効（`cache.enabled: false`） |
| API リクエスト数 | 3 | 4 |
| `run_id` | `20261220T160029Z-8e460ee7` | `20261220T160051Z-0aaf8cc0` |
| `usage_total`（prompt / completion / total） | 12,744 / 4,445 / 17,189 | 18,314 / 6,057 / 24,371 |
| `cost_usd` | 0.0295605 | 0.040992 |
| `wall_time_sec` | 21.715 | 21.427 |
| `error` | なし | なし |

Run 1 は新規キャッシュでも、`identity` の最適化後回答が baseline と同一プロンプトになるため
同一ラン内でキャッシュヒットし、API リクエストは 3 回（baseline 回答・最適化・
`original_geo_statistics_addition` の最適化後回答）になった。Run 2 はキャッシュ無効のため
`identity` の最適化後回答も再サンプリングされ、4 回になった（completion tokens は baseline の
1,238 に対し `identity` 最適化後回答は 1,403 と異なる）。この差により Run 2 の usage / cost は
Run 1 より大きい（2 回の合計費用は $0.07055 で、想定約 $0.06 をやや上回る）。

主要指標（`metrics.objective_mode: paper`、m=1 クエリ・n=5 回答の参考値）:

| 指標 | Run 1 baseline | Run 1 optimized | Run 2 baseline | Run 2 optimized |
|---|---:|---:|---:|---:|
| `citation_rate` | 1.0（5/5） | 1.0（5/5） | 1.0（5/5） | 1.0（5/5） |
| `word_count_impression` | 0.25121836 | 0.04179696 | 0.26640876 | 0.09355066 |
| `pawc` | 0.17905144 | 0.02825661 | 0.19841488 | 0.06547247 |

（optimized は `original_geo_statistics_addition`。回答テキスト 5 本ずつと最適化後文書は
Run 1 / Run 2 で完全一致せず、最適化後文書の文字数も 6,175 / 6,283 と異なった。
Run 1 では `identity` の最適化後回答がキャッシュヒットにより baseline と同一だった。）

2 回の差と分散の程度（2 値の平均、差、標本標準偏差 s（n−1）、平均に対する相対差）:

| phase | 指標 | Run 1 | Run 2 | 平均 | 差（絶対値） | s（n−1） | 相対差 |
|---|---|---:|---:|---:|---:|---:|---:|
| baseline | `word_count_impression` | 0.25121836 | 0.26640876 | 0.25881356 | 0.01519040 | 0.01074124 | 5.87% |
| baseline | `pawc` | 0.17905144 | 0.19841488 | 0.18873316 | 0.01936344 | 0.01369202 | 10.26% |
| optimized | `word_count_impression` | 0.04179696 | 0.09355066 | 0.06767381 | 0.05175370 | 0.03659540 | 76.48% |
| optimized | `pawc` | 0.02825661 | 0.06547247 | 0.04686454 | 0.03721586 | 0.02631559 | 79.41% |
| baseline / optimized | `citation_rate` | 1.0 | 1.0 | 1.0 | 0.0 | 0.0 | 0.0% |

差分（optimized − baseline）の比較:

| 指標 | Run 1 | Run 2 | 差（絶対値） |
|---|---:|---:|---:|
| `word_count_impression` | -0.20942140 | -0.17285810 | 0.03656330 |
| `pawc` | -0.15079484 | -0.13294242 | 0.01785242 |
| `citation_rate` | 0.0 | 0.0 | 0.0 |

- **結論**: 実 LLM（temperature > 0）では、同一 manifest 条件でも回答・最適化文書・指標は
  完全一致しない。2 回の差は baseline の客観指標で平均の約 6〜10%、optimized では約 76〜79%
  に達した。`citation_rate` は両方とも 1.0（5/5）だったが、2 回・1 クエリ・5 回答のみの
  結果であり、安定性の根拠にはならない。再現性の定量評価には複数クエリ（`limit`）と
  複数反復（3 回以上）が必要である。

### 7.3 キャッシュの挙動（参考）

Run 1 と同じ一時キャッシュ（3 エントリ）を使い、別の一時 `experiments_dir` で
`cache.enabled: true` のまま再実行した（`run_id: 20261220T160112Z-266986ef`）。

| 項目 | 結果 |
|---|---|
| API リクエスト数 | 0（キャッシュヒット） |
| `usage_total` | `prompt_tokens: 0`、`completion_tokens: 0`、`total_tokens: 0` |
| `cost_usd` | `0.0` |
| `wall_time_sec` | 1.218 |
| 回答・最適化文書 | Run 1 と完全一致（baseline 5 本・optimized 5 本） |
| 評価指標 | Run 1 と完全一致（baseline `word_count_impression: 0.25121836`、`pawc: 0.17905144`、optimized `word_count_impression: 0.04179696`、`pawc: 0.02825661`） |
| キャッシュファイル | 3 エントリのまま変化なし |

Run 1 との差分は `run_id`、`started_at` / `finished_at`、`wall_time_sec`、
`usage` / `cost_usd`（comparison の `baseline_usage` / `baseline_cost_usd` を含む）、
および一時ディレクトリが異なることによる `config.experiments_dir` のみで、プロンプト・
応答・引用・指標・派生指標は一致した。

- 同一キャッシュを使った再実行は、プロバイダ呼び出し 0 回・`usage_total` 0・`cost_usd` 0 で
  同一の応答と指標を返す。結果を完全に再生したい場合はキャッシュを保持する。
- 新しいサンプリングを得たい場合は、キャッシュを削除するか `cache.enabled: false` に
  するか、実行ごとに別の `cache.path` を指定する。キャッシュのヒット有無は `manifest.json`
  には記録されないため、`usage_total` / `cost_usd` が 0 かどうかと実行メモで判断する。
- キャッシュファイルにはプロンプトと応答（GEO-Bench 本文を含む）が入るため、
  `experiments/` と同様にコミット・外部共有しない。

### 7.4 再現時の注意事項（E20 時点）

- **git 状態**: 現時点でリポジトリに初回コミットが無いため、E20 の `manifest.json` は
  `git_sha: null`、`dirty: true` になる。初回コミット後は `git_sha` に 40 桁のコミット SHA が
  記録される。再現時は `git_sha` / `dirty` / `uv_lock_sha256` / `dataset_revision` /
  `upstream_commit` と `config`（評価条件の項目）を照合する。
- **単価**: `configs/pricing.yaml` の単価はサンプル / 要確認であり、E19 / E20 の `cost_usd` は
  その単価による換算値である。実際の請求額は利用するモデル・エンドポイントの単価で確認し、
  必要なら `configs/pricing.yaml` と `docs/real-smoke-cost-estimate.md` を更新する。
- **成果物の保存**: `experiments/` は `.gitignore` 対象。結果・キャッシュ・GEO-Bench 由来の
  本文はコミットしない。E20 の実 LLM 実行は一時ディレクトリで行い、リポジトリ内に結果を
  残していない。
- **モデルスナップショット**: API 応答のモデル名は `gpt-5.4-mini-2026-03-17` だった。
  プロバイダのスナップショット更新で挙動が変わり得るため、必要なら日付付きスナップショット名を
  `model` に指定し、`configs/pricing.yaml` にも同名キーを登録する。
- **秘密情報**: `OPENAI_API_KEY` は環境変数でのみ渡し、`.env` を worktree にコピーしない。
  キーの値をログ・文書・結果・テストに書かない。

---

## 8. GEO-Bench 上での QI-GEO 再現実験（issue #33）

### 8.1 目的と論文の条件

論文（QI-GEO, arXiv:2609.27845v1）の主張値を GEO-Bench 上で追試する。論文 §V〜§VI
と GEO 原論文（arXiv:2311.09735）§2.2・§3 の条件は次のとおり。

| 項目 | QI-GEO 論文（arXiv:2609.27845v1） | GEO 原論文（arXiv:2311.09735） |
|---|---|---|
| データセット | GEO-Bench（10,000 query-document instances、各クエリに固定 5 候補文書と最適化対象の target document）＋ ExtendedGEOBench（同じ情報需要の 5 言い換えクエリ）。ExtendedGEOBench は公開を確認できず対象外（U1） | GEO-Bench（10K: train 8K / val 1K / test 1K、各クエリに top 5 source の cleaned text） |
| 回答生成 | 論文 §V に回答生成モデル・温度・回答本数 n・評価クエリ数の明示がない | `gpt-3.5-turbo`、temperature 0.7、5 responses/query、5 random seeds |
| 最適化 | 関係抽出（REBEL 等）→ KG 1 ホップ拡張 → ギャップ検出 → 収束度ランキング → `Qwen2.5 7B` による局所書き換え。公式コードは非公開 | 9 GEO 手法（プロンプト）を対象文書に適用 |
| 客観指標 | Word Count Impression（WC）、Position Impression（PI）、Position-Adjusted Word Count（PAWC、式(8) は原論文 (3) と同じ）。主指標は PAWC | 定義は式(2)(3)。相対改善式(4) |
| 主観指標 | 7 次元（relevance / influence / uniqueness / diversity / follow-up / subjective position / subjective volume 相当）を 5 点で評価し平均。LLM judge | G-Eval（7 下位観点、GPT-3.5）。PAWC と平均・分散を揃える正規化を行う |
| 安定性指標 | Mean Gain、WTR、WCP、Downside Risk（IF-GEO [8]） | — |
| 論文の主な主張値 | single query: cited rate `0.657 → 0.726`（+10.5%）、PAWC `0.2137 → 0.2407`（+12.6%）、主観 `2.332 → 2.743`（+17.6%）。multi-query ×5: cited rate `0.713 → 0.772`（+8.3%）、PAWC `0.2038 → 0.2363`（**+15.9%**）、主観 `2.137 → 2.503`（+17.1%）。single の WTR 0.70、DR 0.011、citation gains は losses の約 2.2 倍（multi は 1.9 倍、net +68 / +293） | 手法により PAWC +30〜40%、主観 +15〜30% など（GEO 手法の比較） |

論文 §V は回答生成モデル・n・単一クエリ設定のクエリ本数を明示していないため、数値
の直接比較には次の差がある（§8.5 で詳述）。

### 8.2 再現した範囲と設定

本実験はこのリポジトリの実装で GEO-Bench test split の固定サブセットを評価する。

| 項目 | 設定値（`configs/geobench-qi-geo.yaml`） | 論文との差 |
|---|---|---|
| データセット | `GEO-Optim/geo-bench` test split（revision `d60a5051227ab4b7e8f63429a3d25a574a827f9f`）、`limit: 30`、`seed: 42` | 論文は GEO-Bench 全体（10K の test 1K）と ExtendedGEOBench。本実験は test 1K から固定 30 件のサブセット、ExtendedGEOBench なし |
| 文書プール | 各 item の固定 `sources`（平均 4.996 件、target は `sugg_idx`）、最適化対象は `target_index` のみ | 固定 5 候補・target 最適化は同じ。一部 item は 5 件未満 |
| 回答生成 | `gpt-5.4-mini`、temperature `0.7`、`n: 3`、`max_tokens: 1024` | モデル・n は異なる可能性がある（論文に明示なし。GEO 原論文は gpt-3.5-turbo / n=5） |
| optimizer | レジストリ 12 件: `identity`、`original_geo_*` 9 件、`generic_llm`、`qi_geo` | 論文は提案手法 QI-GEO と原論文 9 手法・generic baseline の比較。本実験は同一条件で 12 件を評価 |
| QI-GEO | `qi_geo:` 既定値（chunk 8000 / overlap 500 / max_expansion_terms 20 / max_intents 5 / max_gaps 5 / max_edits 5 / max_tokens_per_call 1024 / kg_vocabulary_path null / preserve_numbers・preserve_citations・require_claim_check true / diagnostics true） | 公式実装が非公開のため、事前登録した §9 の自前実装（段階 01〜08・05.5）。関係抽出・KG は外部モデル/グラフではなく本リポジトリの実装。プロンプト・閾値・ガードレールは本実行の結果を見て変更しない |
| 客観指標 | `metrics.objective_mode: paper`、`pos_index_base: 0`、`word_count_definition: all_tokens`、`citation_rate` | 論文の式に合わせた自前実装。`citation_rate` は n 本の回答単位で対象文書の引用を数える（論文の「クエリのうち引用された割合」と集計単位が異なる） |
| 主観指標（G-Eval） | `subjective.enabled: true`、`scoring: parse`、`max_items: 5`。対象文書（`target_index`）のみ、7 観点 × `n` 回答 × 2 条件（baseline / optimized） | 論文の 7 観点・5 点平均・LLM judge に合わせるが、プロンプトは vendored G-Eval（`third_party/geo_optim/prompts/geval/`）、判定モデルは回答生成と同じ `gpt-5.4-mini`、parse 方式。PAWC への平均・分散正規化は行わず生の 1〜5 点平均。全 item ではなく先頭 5 件 |
| 安定性指標 | `derived_metrics`: Mean Gain / WTR / WCP / Downside Risk（`benchmarks/metrics/derived.py`） | IF-GEO の定義（式(1)(2)(6)(7)(8)）。論文は値のみ報告しクエリ単位 CI はない。本実験はクエリ単位ブートストラップ 95% CI も参考値として算出 |
| 費用上限 | `budget_usd: 15.0`（累積の記録費用が上限を超えたら中止）、`pricing_path: configs/pricing.yaml`、`web_search` 不使用 | 論文に費用上限なし |

`benchmarks/runner.py` への issue #33 の変更:

- `subjective.enabled: true` を有効化し、`subjective_impression`（7 観点）を
  `item.target_index` に対して呼ぶ。`subjective.max_items`（省略時 null）で先頭 N
  件だけを採点し、`subjective_baseline`（item ごと 1 件）と `subjective`
  （item × optimizer）records、および `derived_metrics`（`metric: "subjective"`）
  を `results.jsonl` に記録する。失敗スコア（`None`）は平均から除外する。
- `budget_usd`（正の数、省略時 null）を設定可能にし、LLM 呼び出し後に累積の記録
  費用を `pricing` で換算して上限超過なら `BudgetExceededError` で中止する（未登録
  モデルで費用が `None` のときは既存の警告のみでガードしない）。
- CLI に `--limit` と `--experiments-dir` を追加し、設定 YAML を変えずに小規模実行
  や出力先変更ができる（`--dry-run` も同じ上書きを反映）。
- 主観の `parse` 方式は、実 LLM が評価フォームのラベル（`Source [1]:` など）を
  復唱した場合に `[1]` を点数と誤認し、`max_tokens=16` では復唱の途中で応答が
  切れていた（#33 のパイロットで確認）。評価基準・プロンプトは変えず、実装側で
  角括弧の引用番号を無視して最後のコロン後の数値を読み、応答上限を 64 にした
  （`benchmarks/metrics/subjective.py`、テスト `tests/unit/test_subjective.py`）。

実行コマンド（リポジトリルート。キーは環境変数でのみ渡す）:

```sh
# 設定検証のみ（API を呼ばない）
uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml --dry-run

# 最小スケールの動作確認（先頭 3 件、上限は同じ 15 USD）
set -a; . ./.env; set +a
uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml --limit 3

# 本実行（30 件）
set -a; . ./.env; set +a
uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml
```

出力は `experiments/<run_id>/manifest.json`、`results.jsonl`、QI-GEO の診断
`experiments/<run_id>/qi_geo/*.json` のみ（`.gitignore` 対象）。GEO-Bench の
データ内容・回答・最適化文書はコミットしない。API キーは環境変数で渡し、値はログ
・文書・結果に書かない。

### 8.3 費用見積りと実行記録

| 実行 | `run_id` | 条件 | 件数 | 回答数 | 記録費用 (USD) | tokens (prompt / completion / total) | wall time |
|---|---|---|---:|---:|---:|---|---:|
| 動作確認（pilot） | `20261221T144021Z-a208da72` | `--limit 3`、その他は本実行と同じ | 3 | baseline 9 + optimized 108 = 117 | 0.8646135 | 680,354 / 78,744 / 759,098 | 1,177.28 s（19.6 分） |
| 本実行 | `20261221T150007Z-7c5b2dd1` | `limit: 30`、`seed: 42`、`n: 3`、主観は先頭 5 件 | 30 | baseline 90 + optimized 1,080 = 1,170 | **4.16297625** | 2,705,255 / 474,230 / 3,179,485 | 4,365.61 s（72.8 分） |

- 2 実行とも `error` なし。記録費用の合計は **5.02758975 USD**（上限 15 USD/実行）。
  実行前の概算は pilot（3 件）約 0.8〜1.6 USD、本実行（30 件）約 6〜15 USD（保守的
  上限）で、上限内に収まった。
- 実行は同じ LLM JSONL キャッシュ `experiments/.cache/llm_cache.jsonl` を共有した。
  pilot と本実行の先頭 3 件は同じ prompt・設定の呼び出しがキャッシュヒットした
  ため、本実行の `cost_usd` はその分を含まない（記録額の合計は pilot + 本実行）。
  単価は `configs/pricing.yaml` のサンプル値（`gpt-5.4-mini`、入力 $0.75 / 出力
  $4.50 per 1M）で、`web_search` は不使用。実請求額は未確認。
- 本実行の費用内訳（`results.jsonl` の記録から重複を除いて集計）:

| 記録種別 | 費用 (USD) |
|---|---:|
| `baseline_answers`（30 件） | 0.149433 |
| `optimized_document`（12 optimizer × 30 件） | 1.835870 |
| `optimized_answers`（12 optimizer × 30 件） | 1.620818 |
| `subjective_baseline`（5 件） | 0.047465 |
| `subjective`（5 件 × 12 optimizer） | 0.509389 |
| **合計（manifest の `cost_usd`）** | **4.162976** |

- 主観 G-Eval の呼び出しは、pilot の実行中に実 LLM の応答が評価フォームのラベル
  （`- Relevance for Source [1]: 4` など）を復唱し、既存の `parse_score` が
  `[1]` を点数と誤認すること、`max_tokens=16` では復唱の途中で応答が切れることを
  確認した。判定基準・プロンプトは変えず、`benchmarks/metrics/subjective.py` の
  parse を「角括弧の引用番号を無視し、最後のコロン後の最初の数値を見る」ようにし、
  `PARSE_MAX_TOKENS` を 64 に増やした（テスト `tests/unit/test_subjective.py`）。
  pilot の主観スコアはこの修正前のものであり、以下の結果には使わない。本実行は
  修正後に実行した。
- 本実行の `results.jsonl` は 1,945 レコード。主観の採点対象は先頭 5 件で、G-Eval
  の metric slot は baseline 5 × 3 回答 × 7 = 105、optimized 5 × 12 optimizer ×
  3 回答 × 7 = 1,260 の計 1,365。`None`（応答から点数を取れず 1 回再試行しても
  失敗）は 21 slot で、平均から除外した。

### 8.4 結果

以下は本実行（`20261221T150007Z-7c5b2dd1`、30 件）の集計。クエリ単位の
ブートストラップ 95% CI は、item ごとの paired delta を復元抽出 10,000 回
（seed 42）したパーセンタイル区間（2.5% / 97.5%）。`identity` は
baseline と同じ文書・回答なので delta はすべて 0（WTR は 1.0）。

#### 8.4.1 客観指標（平均）

| optimizer | PAWC base | PAWC opt | ΔPAWC [95% CI] | WC base | WC opt | ΔWC | cite base | cite opt | Δcite |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `identity` | 0.0866 | 0.0866 | +0.0000 [+0.0000, +0.0000] | 0.1214 | 0.1214 | +0.0000 | 0.7222 | 0.7222 | +0.0000 |
| `original_geo_authoritative` | 0.0866 | 0.0950 | +0.0084 [-0.0106, +0.0282] | 0.1214 | 0.1329 | +0.0115 | 0.7222 | 0.7333 | +0.0111 |
| `original_geo_cite_sources` | 0.0866 | 0.0837 | -0.0029 [-0.0228, +0.0184] | 0.1214 | 0.1171 | -0.0043 | 0.7222 | 0.7444 | +0.0222 |
| `original_geo_easy_to_understand` | 0.0866 | 0.0960 | +0.0094 [-0.0099, +0.0304] | 0.1214 | 0.1347 | +0.0133 | 0.7222 | 0.7111 | -0.0111 |
| `original_geo_fluency_optimization` | 0.0866 | 0.0833 | -0.0032 [-0.0287, +0.0201] | 0.1214 | 0.1221 | +0.0007 | 0.7222 | 0.7667 | +0.0444 |
| `original_geo_keyword_stuffing` | 0.0866 | 0.0823 | -0.0043 [-0.0227, +0.0139] | 0.1214 | 0.1128 | -0.0086 | 0.7222 | 0.7111 | -0.0111 |
| `original_geo_quotation_addition` | 0.0866 | 0.0128 | -0.0737 [-0.1048, -0.0472] | 0.1214 | 0.0193 | -0.1021 | 0.7222 | 0.1333 | -0.5889 |
| `original_geo_statistics_addition` | 0.0866 | 0.0763 | -0.0102 [-0.0349, +0.0120] | 0.1214 | 0.1094 | -0.0120 | 0.7222 | 0.7222 | +0.0000 |
| `original_geo_technical_terms` | 0.0866 | 0.0958 | +0.0092 [-0.0183, +0.0395] | 0.1214 | 0.1363 | +0.0149 | 0.7222 | 0.7667 | +0.0444 |
| `original_geo_unique_words` | 0.0866 | 0.0951 | +0.0085 [-0.0170, +0.0329] | 0.1214 | 0.1321 | +0.0107 | 0.7222 | 0.8000 | +0.0778 |
| `generic_llm` | 0.0866 | 0.0950 | +0.0084 [-0.0146, +0.0306] | 0.1214 | 0.1338 | +0.0124 | 0.7222 | 0.7778 | +0.0556 |
| `qi_geo` | 0.0866 | 0.1067 | +0.0202 [-0.0038, +0.0510] | 0.1214 | 0.1513 | +0.0299 | 0.7222 | 0.7667 | +0.0444 |

主指標 PAWC の `qi_geo` は 0.0866 → 0.1067（+0.0202、相対 +23.3%、95% CI
[-0.0038, +0.0510]）。item 単位では 13 件が正、5 件が同値、12 件が負だった。
`word_count_impression` は +0.0299（相対 +24.7%）、`citation_rate` は
0.7222 → 0.7667（+4.44 ポイント、相対 +6.2%）で、いずれも点推定は正だが PAWC の
CI は 0 を含む。`original_geo_quotation_addition` は引用を大きく落とし
（`citation_rate` 0.1333）、PAWC も -0.0737 と負に大きく振れた。

#### 8.4.2 派生指標（identity 比）

主指標 PAWC:

| optimizer | mean_gain | WTR | WCP | DR |
|---|---:|---:|---:|---:|
| `identity` | +0.0000 | 1.0000 | +0.0000 | 0.0000 |
| `original_geo_authoritative` | +0.0084 | 0.5667 | -0.1085 | 0.0010 |
| `original_geo_cite_sources` | -0.0029 | 0.5000 | -0.1229 | 0.0014 |
| `original_geo_easy_to_understand` | +0.0094 | 0.5667 | -0.0825 | 0.0008 |
| `original_geo_fluency_optimization` | -0.0032 | 0.5667 | -0.1829 | 0.0028 |
| `original_geo_keyword_stuffing` | -0.0043 | 0.5000 | -0.1296 | 0.0015 |
| `original_geo_quotation_addition` | -0.0737 | 0.2333 | -0.3143 | 0.0119 |
| `original_geo_statistics_addition` | -0.0102 | 0.5000 | -0.2411 | 0.0030 |
| `original_geo_technical_terms` | +0.0092 | 0.5667 | -0.1769 | 0.0019 |
| `original_geo_unique_words` | +0.0085 | 0.6000 | -0.1898 | 0.0021 |
| `generic_llm` | +0.0084 | 0.6333 | -0.1817 | 0.0017 |
| `qi_geo` | +0.0202 | 0.6000 | -0.0944 | 0.0006 |

`word_count_impression` と `citation_rate` の派生指標（`derived_metrics` レコード）:

| optimizer | WC mean_gain | WC WTR | WC WCP | WC DR | cite mean_gain | cite WTR | cite WCP | cite DR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `identity` | +0.0000 | 1.0000 | +0.0000 | 0.0000 | +0.0000 | 1.0000 | +0.0000 | 0.0000 |
| `original_geo_authoritative` | +0.0115 | 0.6000 | -0.1237 | 0.0014 | +0.0111 | 0.8667 | -1.0000 | 0.0444 |
| `original_geo_cite_sources` | -0.0043 | 0.5000 | -0.1802 | 0.0029 | +0.0222 | 0.9000 | -0.3333 | 0.0111 |
| `original_geo_easy_to_understand` | +0.0133 | 0.5667 | -0.1140 | 0.0014 | -0.0111 | 0.8667 | -0.6667 | 0.0259 |
| `original_geo_fluency_optimization` | +0.0007 | 0.5667 | -0.2637 | 0.0050 | +0.0444 | 0.9333 | -0.3333 | 0.0074 |
| `original_geo_keyword_stuffing` | -0.0086 | 0.4667 | -0.1802 | 0.0026 | -0.0111 | 0.9000 | -1.0000 | 0.0407 |
| `original_geo_quotation_addition` | -0.1021 | 0.2333 | -0.4490 | 0.0218 | -0.5889 | 0.3000 | -1.0000 | 0.5370 |
| `original_geo_statistics_addition` | -0.0120 | 0.5333 | -0.3198 | 0.0054 | +0.0000 | 0.8667 | -1.0000 | 0.0556 |
| `original_geo_technical_terms` | +0.0149 | 0.5667 | -0.2528 | 0.0036 | +0.0444 | 0.9333 | -0.3333 | 0.0074 |
| `original_geo_unique_words` | +0.0107 | 0.6000 | -0.2733 | 0.0042 | +0.0778 | 0.8667 | -0.3333 | 0.0148 |
| `generic_llm` | +0.0124 | 0.6667 | -0.2633 | 0.0034 | +0.0556 | 0.9333 | -0.3333 | 0.0074 |
| `qi_geo` | +0.0299 | 0.6000 | -0.1095 | 0.0009 | +0.0444 | 0.9667 | -0.3333 | 0.0037 |

#### 8.4.3 主観指標（G-Eval 7 観点、先頭 5 件）

`baseline` は全 optimizer で同じ 5 件・15 回答に対する平均、`optimized` は各
optimizer の回答に対する平均。スコアは 7 観点の1〜5 点平均（生の平均、PAWC への
正規化なし）。

| optimizer | items | baseline | optimized | Δ [95% CI] | WTR | WCP | DR |
|---|---:|---:|---:|---:|---:|---:|---:|
| `identity` | 5 | 2.9905 | 2.9905 | +0.0000 [+0.0000, +0.0000] | 1.0000 | +0.0000 | 0.0000 |
| `original_geo_authoritative` | 5 | 2.9905 | 2.6857 | -0.3048 [-0.6381, +0.0000] | 0.4000 | -0.8571 | 0.2254 |
| `original_geo_cite_sources` | 5 | 2.9905 | 2.8952 | -0.0952 [-0.2667, +0.0857] | 0.4000 | -0.3333 | 0.0408 |
| `original_geo_easy_to_understand` | 5 | 2.9905 | 3.0238 | +0.0333 [-0.2619, +0.2571] | 0.8000 | -0.5238 | 0.0549 |
| `original_geo_fluency_optimization` | 5 | 2.9905 | 2.9825 | -0.0079 [-0.1476, +0.1143] | 0.6000 | -0.2778 | 0.0159 |
| `original_geo_keyword_stuffing` | 5 | 2.9905 | 2.8794 | -0.1111 [-0.2952, +0.0095] | 0.4000 | -0.4603 | 0.0446 |
| `original_geo_quotation_addition` | 5 | 2.9905 | 1.4025 | -1.5879 [-2.8444, -0.3314] | 0.2000 | -3.4286 | 4.5362 |
| `original_geo_statistics_addition` | 5 | 2.9905 | 2.9054 | -0.0851 [-0.6476, +0.2971] | 0.8000 | -1.1429 | 0.2612 |
| `original_geo_technical_terms` | 5 | 2.9905 | 3.2000 | +0.2095 [+0.1429, +0.2762] | 1.0000 | +0.0952 | 0.0000 |
| `original_geo_unique_words` | 5 | 2.9905 | 3.1889 | +0.1984 [+0.0841, +0.3111] | 1.0000 | +0.0000 | 0.0000 |
| `generic_llm` | 5 | 2.9905 | 2.9714 | -0.0190 [-0.5048, +0.3429] | 0.8000 | -0.9048 | 0.1637 |
| `qi_geo` | 5 | 2.9905 | 3.0286 | +0.0381 [-0.2095, +0.2286] | 0.8000 | -0.4286 | 0.0367 |

`qi_geo` の item 別 Δ は +0.2381、-0.4286、+0.2857、0.0000、+0.0952（3 勝 1 分 1
敗）で、平均 +0.0381（相対 +1.27%）、95% CI は 0 を含む。全 optimizer × 5 件の
7 観点平均:

| 観点 | baseline | optimized | Δ |
|---|---:|---:|---:|
| `diversity_detailed` | 2.4000 | 2.4944 | +0.0944 |
| `follow_detailed` | 2.8000 | 2.6111 | -0.1889 |
| `influence_detailed` | 3.2667 | 3.0778 | -0.1889 |
| `relevance_detailed` | 3.7333 | 3.6611 | -0.0722 |
| `subjcount_detailed` | 2.6667 | 2.7444 | +0.0778 |
| `subjpos_detailed` | 3.4667 | 3.0917 | -0.3750 |
| `uniqueness_detailed` | 2.6000 | 2.2833 | -0.3167 |

`qi_geo` の 7 観点 Δ は diversity +0.2000、follow +0.0667、influence -0.0667、
relevance -0.0667、subjcount +0.3333、subjpos -0.2000、uniqueness 0.0000 だった。

#### 8.4.4 QI-GEO の段階 01〜08（英語文書での動作）

- 30 件すべてで段階 01 の抽出が成功（`extraction_fallback: false` 30/30）。
  段階 02 共参照は 35 ok / 1 skipped、段階 03 関係抽出は 40 ok（複数チャンクの
  item を含む）、段階 04 KG 対応付け 30/30 ok、段階 05 1 ホップ拡張 30/30 ok、
  段階 06 ギャップ検出 40 ok。QI-GEO の LLM 呼び出しは合計 371 回。
- 段階 08 の編集提案は 139 件（適用 78、破棄 61）。破棄理由は
  `anchor_already_edited` 40、`claim_changed` 18、`number_added` 3。ガードレール
  は既定のまま緩めていない。30/30 件で文書が変化し、合計 +17,857 文字（平均
  +595.23 文字/件、最小 +19、最大 +1,162）。
- 失敗・例外による実行停止はなし。英語の GEO-Bench 文書でも段階 01〜08 は完走した
  （段階 02 の skipped 1 は空/対象 mention なしのチャンクとして安全側に記録）。

### 8.5 論文の主張との比較・結論・限界

| 指標 | 論文（QI-GEO, arXiv:2609.27845v1） | 本実験（`qi_geo`、30 件 / 主観 5 件） | 比較 |
|---|---|---|---|
| cited rate（単一クエリ / 5 言い換え） | 0.657 → 0.726（+10.5%）/ 0.713 → 0.772（+8.3%） | 0.7222 → 0.7667（+4.44pt、+6.2%）。95% CI [-0.0111, +0.1111] | 方向は同方向（上昇）。大きさは論文より小さい。CI は 0 を含む |
| PAWC（相対改善） | 単一 +12.6%、multi-query +15.9% | 0.0866 → 0.1067（+0.0202、**+23.3%**）。95% CI [-0.0038, +0.0510] | 点推定は正で論文より大きいが、ベースライン水準が 0.0866 vs 0.21 と異なり、CI は 0 を含む |
| 主観（7 観点平均） | 2.332 → 2.743（+0.411、+17.6%）/ 2.137 → 2.503（+0.366、+17.1%） | 2.9905 → 3.0286（+0.0381、**+1.27%**）。95% CI [-0.2095, +0.2286] | 方向はわずかに正だが、大きさは再現せず、CI は 0 を含む。尺度・判定モデルも異なる |
| WTR（PAWC） | 単一 0.70（Table IV の multi 改善率平均は 0.67） | 0.6000 | 論文より低い |
| WCP / DR（PAWC） | DR 0.011（WCP の記載なし） | WCP -0.0944、DR 0.0006 | 尺度が異なるため直接比較不可。下振れは残る |
| citation gains / losses | gains は losses の約 2.2 倍（multi 1.9 倍、net +68 / +293） | PAWC は 13 件正 / 5 件同値 / 12 件負 | 件数ベースでは利得が損失を大きく上回らない |

- **結論**: QI-GEO の点推定は論文と同じ方向（PAWC +23.3%、WC +24.7%、cited
  rate +4.44 ポイント、主観 +1.27%）を示したが、30 件（主観は 5 件）の固定
  サブセットでは PAWC・主観ともクエリ単位ブートストラップ 95% CI が 0 を含み、
  主観の +17.6% と WTR 0.70 は再現できなかった。**論文の主張値の再現としては
  部分的一致（結論不能）** と記録する。改善の有無を確定するには件数・反復・
  主観サンプルの追加が必要。
- **限界**:
  - データは GEO-Bench test 1,000 件の先頭 30 件（seed 42）のみ。ExtendedGEOBench
    と multi-query ×5 は非公開・未実施。論文のクエリ本数・n・回答生成モデルは
    明示されておらず、回答生成は `gpt-5.4-mini` / `n=3`（GEO 原論文は
    `gpt-3.5-turbo` / n=5）で異なる。1 回の実行のみで実行間変動を評価していない。
  - 主観は 5 件だけ、対象文書のみ、生の 1〜5 点平均（PAWC への平均・分散正規化
    なし）、判定モデルは回答生成と同じ `gpt-5.4-mini`。G-Eval は vendored プロンプト
    の parse 方式（上流の logprob 方式ではない）で、pilot 後に parse の引用番号
    誤認と max_tokens 切れを修正した（プロンプト・評価基準は不変）。`None` 21
    slot は平均から除外し、失敗率は低いが無作為ではない。
  - QI-GEO は公式コードが非公開のため §9 の自前実装（段階 01〜08、関係抽出・KG は
    LLM とローカル処理で、論文の REBEL 等や Qwen2.5 7B とは異なる）。ガード
    レールで 61/139 の提案を破棄しており、編集の質・量は論文と同一ではない。
  - 客観指標は `paper` モードの自前実装。`citation_rate` は n=3 回答単位で対象文書
    の引用を数えるため、論文の「クエリのうち引用された割合」と集計単位が異なる。
    一部 item は source が 5 件未満、`cleaned_text` は上流のような GPT-3.5 整形を
    していない。数値の絶対水準（ベースライン PAWC 0.0866 対論文 0.21 など）は
    モデル・データ・実装の差を含み、直接比較できない。
  - 費用はサンプル単価による記録額で、実請求額は未確認。pilot と本実行の記録額を
    分けて示した（キャッシュ共有のため本実行単独では pilot 分の一部が 0 扱い）。
