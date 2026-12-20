# 再現実験プロトコル

| 項目 | 値 |
|---|---|
| 文書ステータス | 最終版（E21 / `docs/implementation-plan.md` T6-4 完了。E19 の実測値と E20 の再現性検証結果を保持し、`README.md` §11〜§14 との最終整合を実施済み） |
| 作成日 | 2026-12-20（E19 初版）、2026-12-20（E20 追記、UTC）、2026-12-20（E21 最終整合） |
| 対象設定 | `configs/real-smoke.yaml`（実 LLM 最小スモーク）、`configs/smoke.yaml`（Fake LLM） |
| 実 API 実行状況 | **実行済み（2026-12-20）**: E19 実 LLM 最小スモーク成功（`run_id: 20261220T155222Z-37b30cd1`、`cost_usd: 0.0282645`、`error` なし）。E20 実 LLM 再現性検証 2 回（`run_id: 20261220T160029Z-8e460ee7` / `20261220T160051Z-0aaf8cc0`）とキャッシュ再実行（`run_id: 20261220T160112Z-266986ef`、費用 0）。実測値は §6・§7 |
| 関連文書 | `README.md` §11〜§14 / `documents/plan.md` §8, §10 / `docs/implementation-plan.md` §4.3, T6-2, T6-3, T6-4 / `docs/real-smoke-cost-estimate.md` / `docs/upstream-audit.md` / `docs/dod-checklist.md` |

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
| Subjective Score（G-Eval） | 既定で無効（`subjective.enabled: false`）。ランナーは実行しない（有効時は 7 観点 × 5 文書 × 5 回答 = 175 呼び出し/クエリ） | 同左 |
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
