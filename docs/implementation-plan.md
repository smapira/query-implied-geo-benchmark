# GEO-optim/GEO 統合 実装計画書

| 項目 | 値 |
|---|---|
| ステータス | **Approved（2026-12-20 承認済み）— 実装完了（2026-12-20、E1〜E21 完了）** |
| 作成日 | 2026-12-20 |
| 根拠文書 | `documents/plan.md` §13 / `docs/upstream-audit.md` / `docs/adr/0001-upstream-integration.md` |
| 上流コミット | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888`（コード最終更新 `7102d71`） |
| データセット | `GEO-Optim/geo-bench` revision `d60a5051227ab4b7e8f63429a3d25a574a827f9f` |
| 対象フェーズ | Phase 2〜6（Phase 0 完了、Phase 1 は ADR 0001 を 2026-12-20 に承認済み） |

---

## 0. この計画書の位置づけ

`documents/plan.md` §13 は、Phase 0 の調査結果に基づいて「取り込み対象の具体的なファイル・関数・クラス、依存関係、変更予定箇所、テスト方針、リスク、未確定事項」を含む実装計画書を作成することを求めている。本書がそれにあたる。

**Phase 2 以降の実装には、本書の承認が必要である**（§13 の承認ゲート）。

---

## 1. 方針の要約

1. **取り込むものは 3 資産だけ**: 9 手法のプロンプト、客観指標の実装、G-Eval プロンプト。すべて `third_party/geo_optim/` に**無改変**で保存し、`UPSTREAM.md` で追跡する（ADR 0001）。
2. **取り込まないもの**: 検索パイプライン（Google スクレイピング）、旧 OpenAI SDK 呼び出し、`run_geo.py` のオーケストレーション、Gradio リーダーボード、紹介サイト。
3. **評価基盤は固定プールで作る**: GEO-Bench の `sources`（5 文書）をそのまま使い、検索を行わない。
4. **指標は 2 系統を並存させる**: 上流互換（`legacy_upstream`）と論文準拠（`paper`）。差をテストで固定する（§8.2 の要求）。
5. **LLM 呼び出しは 1 つの抽象に集約**: 上流のハードコードモデル名はすべて排除し、プロバイダー非依存にする。
6. **データセットの内容はリポジトリにコミットしない**: CC BY-SA 4.0 の ShareAlike をリポジトリに波及させない。テストフィクスチャは自作の合成データのみ。

---

## 2. 取り込み対象の具体化（ファイル・関数・クラス）

### 2.1 取り込む（Vendoring、無改変）

| 上流の所在 | 具体的な対象 | 取り込み先 | 備考 |
|---|---|---|---|
| `src/utils.py:24-25` | `get_num_words(line)` | `third_party/geo_optim/metrics_objective.py` | 語数カウント（3 文字未満を除外） |
| `src/utils.py:27-40` | `extract_citations_new(text)` | 同上 | nltk ベースの文分割＋引用抽出 |
| `src/utils.py:42-53` | `impression_wordpos_count_simple(sentences, n=5, normalize=True)` | 同上 | 論文 Imp_pwc 相当（差異あり） |
| `src/utils.py:55-64` | `impression_word_count_simple(...)` | 同上 | 論文 Imp_wc 相当（差異あり） |
| `src/utils.py:67-77` | `impression_pos_count_simple(...)` | 同上 | 位置のみ |
| `src/utils.py:80-115` | `impression_para_based(...)` | 同上 | 論文に記載なし。参照用 |
| `src/geo_functions.py:115-265` | 9 手法の `user_prompt` テンプレート（`fluent_optimization_gpt` 〜 `stats_optimization_mine`） | `third_party/geo_optim/prompts/geo_methods/{name}.txt` | テンプレート文字列のみ抽出 |
| `src/geo_functions.py` 全体 | 参照用コピー | `third_party/geo_optim/reference/geo_functions.py` | import しない。抽出の照合用 |
| `src/generative_le.py:7-13` | `query_prompt` | `third_party/geo_optim/prompts/answer_prompt.txt` | 回答生成プロンプト |
| `src/generative_le.py` 全体 | 参照用コピー | `third_party/geo_optim/reference/generative_le.py` | import しない |
| `src/utils.py` 全体 | 参照用コピー | `third_party/geo_optim/reference/utils.py` | import しない。客観指標 6 関数の AST 一致検証（T2-2）用 |
| `geval_prompts/*.txt` × 7 | `relevance_detailed` ほか | `third_party/geo_optim/prompts/geval/` | バイト一致 |
| `LICENSE` | Apache-2.0 全文 | `third_party/geo_optim/LICENSE` | バイト一致（sha256 `1eb85fc9…`） |

### 2.2 ロジックだけ移植する（Adapter）

| 上流の所在 | 対象 | 移植先 | 備考 |
|---|---|---|---|
| `src/geo_functions.py:78-103` | `call_gpt` 内の入れ子関数 `get_summary(tex)` | `src/qigeo/adapters/code_fence.py` の `extract_code_fence(text) -> str` | LLM 出力からフェンス内を取り出す。上流の挙動（"updated" 行の除去、空なら元を返す）を再現 |

### 2.3 再実装する

| 上流の所在 | 対象 | 実装先 | 理由 |
|---|---|---|---|
| `src/utils.py:140-215` | `impression_subjective_impression` ＋ 7 ラッパー | `benchmarks/metrics/subjective.py` | 176 行目の無条件 `return` でデッドコード。再利用不能 |
| `src/generative_le.py:17-45` | `generate_answer` | `benchmarks/evaluators/answer_generator.py` | 固定プール用に再実装。プロンプトだけ上流から使う |
| `src/utils.py:231-284` | `get_answer` | 同上 | 検索結合を剥がす |
| `src/run_geo.py:46-101` | `improve` | `benchmarks/runner.py` | 固定プール用に再実装 |
| （なし） | 論文式 (2)(3) の厳密実装 | `benchmarks/metrics/objective.py` | 上流は論文式と一致しない（audit §7.2） |
| （なし） | 派生指標（Mean Gain / WTR / WCP / DR） | `benchmarks/metrics/derived.py` | 上流に存在しない |

### 2.4 除外する

`src/search_try.py` 全体、`src/run_geo.py` 全体、`src/global_cache.json`、`GEO-Bench/leaderboard/`、`docs/`。

### 2.5 `documents/plan.md` §6 の 8 機能に対する判定

§6 は各機能について「再利用 / 改修 / 再実装 / 除外」の判定と理由を記録することを求めている。Phase 2 の前にここで判定を確定させる。

| 機能（§6） | 優先度 | 判定 | 根拠 | 担当タスク |
|---|---|---|---|---|
| GEO-Bench データセットローダー | P0 | **再実装** | 上流に存在しない（上流は `datasets.load_dataset` を直接呼ぶだけ。audit §6.3） | T4-1 |
| 実験実行基盤 | P0 | **再実装** | `run_geo.py` はライブ検索前提で使えない（Issue #4） | T4-2, T6-1 |
| 未最適化ベースライン | P0 | **再利用（概念）＋再実装** | `run_geo.py:11` の `identity(summary, source) -> summary` の考え方をそのまま使う。呼び出し層は新規 | T5-3 |
| 引用抽出ロジック | P0 | **再利用（vendored）＋改修** | `extract_citations_new` を無改変で保存し、修正版を別に作る | T2-2, T4-3 |
| 引用量・引用位置の評価 | P0 | **再利用（vendored）＋改修** | `impression_word_count_simple` / `impression_pos_count_simple` / `impression_wordpos_count_simple` を無改変で保存。論文準拠版を別に実装 | T2-2, T4-4 |
| 主観評価プロンプト | P1 | **再利用（vendored）** | `geval_prompts/*.txt` 7 ファイルをバイト一致で保存。呼び出し側は再実装 | T2-3, T4-5 |
| 既存 GEO 最適化アルゴリズム | P1 | **再利用（vendored）＋改修** | 9 手法のプロンプトを保存。LLM 呼び出しとフェンス抽出は移植・再実装 | T2-3, T5-4 |
| キャッシュ機構 | P2 | **再実装** | 上流の JSON キャッシュはタプル文字列キーでアンブリック書き込み（audit §9）。旧 SDK のリトライと結合している | T3-3 |

### 2.6 `README.md` §4.2 の比較対象との対応

| 実験群（README §4.2） | 本計画のオプティマイザ | 備考 |
|---|---|---|
| Control（最適化なし） | `identity` | T5-3 |
| Baseline A（一般的な LLM による文書最適化） | `generic_llm` | T5-5。プロンプトは自前 |
| Baseline B（検索クエリを明示した GEO） | `original_geo_*`（9 手法） | T5-4。上流プロンプトをそのまま使う |
| Treatment（Query Implied GEO） | `qi_geo`（スタブ） | T5-5。§9 により本体は今回のスコープ外 |

---

## 3. 変更予定箇所（上流コードに対する変更点）

上流ファイルを直接書き換えることはしない。すべて「新規作成」または「別モジュールへの抽出」である。

| 変更点 | 上流 | 変更後 | 理由 |
|---|---|---|---|
| C1 | `openai.ChatCompletion.create`（`openai<1.0`） | `LLMClient.complete(...)`（新 SDK / OpenAI 互換 API） | §7 の改修対象 |
| C2 | `model='gpt-3.5-turbo-16k'` ハードコード | 設定ファイル + 引数 | 同上 |
| C3 | `os.environ["OPENAI_API_KEY"]` を import 時に評価 | クライアント生成時に検証し、未設定なら明示的エラー | 同上 |
| C4 | `except Exception` + `time.sleep(15)` の無限ループ | 429/5xx/timeout のみ 3 回リトライ（指数バックオフ）。4xx は即エラー | 同上 |
| C5 | タイムアウト未指定 | `timeout` を設定可能に（既定 120 秒） | 同上 |
| C6 | `json.load(open(...))` のキャッシュ（アトミックでない、タプル文字列キー） | JSONL + SHA-256 キーのキャッシュ | 同上 |
| C7 | `print()` のみで実験条件を記録しない | `manifest.json` に全条件を記録 | 同上 |
| C8 | 依存バージョン未固定 | `uv.lock` で固定 | §12 DoD |
| C9 | `summarize_text_identity` で 8,000 文字に切り詰め | 切り詰めなし（論文は「全文を与える」）または設定可 | 論文との差異 |
| C10 | `clean_source_gpt35` による GPT-3.5 整形 | 行わない（データセットの `cleaned_text` をそのまま使う） | 固定プール評価のため |
| C11 | `temperature=0.5` | 既定 0.7（論文準拠）、設定可 | 論文との差異 |

---

## 4. 依存関係

### 4.1 新規に導入する（`pyproject.toml` 案）

```toml
[project]
name = "qigeo"
requires-python = ">=3.12,<3.13"
dependencies = [
    "numpy>=2.0",
    "nltk>=3.9",
    "datasets>=4.0",
    "openai>=2.0",
    "pyyaml>=6.0",
]

[dependency-groups]
dev = [
    "pytest>=8.0",
    "pytest-cov>=5.0",
    "ruff>=0.8",
]

[tool.ruff]
line-length = 100
target-version = "py312"
```

> バージョンは下限のみを示す。実際のバージョンは T3-1 の `uv lock` で確定し、`uv.lock` に固定する。
> 参考: 2026-12-20 時点の PyPI 最新版は openai 3.74.1 / datasets 5.2.0 / nltk 3.10.4 / numpy 2.5.5。
> `openai` は 1.x 系でも 2.x 系でも `OpenAI().chat.completions.create` が使えるため、導入時に最新の安定版を選ぶ。

### 4.2 導入しないもの

| パッケージ | 上流での用途 | 不採用の理由 |
|---|---|---|
| `trafilatura` | Web 本文の抽出 | 検索パイプラインを採用しないため |
| `readabilipy` | HTML の本文抽出 | 同上 |
| `beautifulsoup4` | HTML パース | 同上 |
| `tqdm` | （コード内で未使用） | 未使用 |
| `gradio`, `pandas` | リーダーボード | リーダーボードを採用しないため |
| `requests` | Google 検索 | 同上 |

### 4.3 外部リソース

| リソース | 取得方法 | 備考 |
|---|---|---|
| GEO-Bench test split | `datasets.load_dataset("GEO-Optim/geo-bench", "test", revision="d60a5051…")` | 初回 87.6 MB のダウンロード。ネットワーク必須 |
| nltk データ | `nltk.download("punkt_tab")` | オフライン環境では事前取得が必要 |
| OpenAI 互換 API | 環境変数 `OPENAI_API_KEY`、`OPENAI_BASE_URL` | 設定ファイルでも指定可 |

---

## 5. ディレクトリ構成（`documents/plan.md` §11 からの差分を含む）

```text
query-implied-geo-benchmark/
├── README.md                          # §12 のためセットアップと実行方法を追記
├── pyproject.toml                     # 新規
├── uv.lock                            # 新規
├── THIRD_PARTY_NOTICES.md             # 新規
├── configs/
│   ├── default.yaml
│   ├── smoke.yaml                     # スモーク用（1 クエリ、fake LLM）
│   └── pricing.yaml                   # モデル単価（見積り用。未確定）
├── third_party/
│   └── geo_optim/
│       ├── LICENSE
│       ├── UPSTREAM.md
│       ├── metrics_objective.py
│       ├── reference/
│       │   ├── geo_functions.py
│       │   └── generative_le.py
│       └── prompts/
│           ├── answer_prompt.txt
│           ├── geo_methods/*.txt      # 9 件
│           └── geval/*.txt            # 7 件
├── src/
│   └── qigeo/
│       ├── __init__.py
│       ├── llm/                       # ★ §11 への追加
│       │   ├── base.py
│       │   ├── openai_client.py
│       │   ├── fake.py
│       │   └── cache.py
│       ├── optimizers/
│       │   ├── base.py
│       │   ├── registry.py
│       │   ├── identity.py
│       │   ├── original_geo.py
│       │   ├── generic_llm.py
│       │   └── qi_geo.py
│       └── adapters/
│           ├── upstream_metrics.py
│           ├── upstream_prompts.py
│           └── code_fence.py
├── benchmarks/
│   ├── datasets/geobench.py
│   ├── baselines/                     # identity / original_geo の薄いラッパー
│   ├── evaluators/
│   │   ├── answer_generator.py
│   │   └── citation.py
│   ├── metrics/
│   │   ├── objective.py
│   │   ├── subjective.py
│   │   └── derived.py
│   └── runner.py
├── experiments/                       # ローカル保存。.gitignore 対象（結果はコミットしない）
├── tools/
│   └── verify_provenance.py           # vendored ファイルの SHA-256 検証
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
└── docs/
    ├── adr/0001-upstream-integration.md
    ├── upstream-audit.md
    ├── implementation-plan.md
    ├── upstream-integration.md        # Phase 2
    └── reproduction-protocol.md       # Phase 6
```

**§11 からの差分**: `src/qigeo/llm/` を追加した。プロバイダー非依存の LLM クライアントとキャッシュを置く場所が §11 に無かったため。

---

## 6. データモデルとインターフェース

### 6.1 データセット

```python
# benchmarks/datasets/geobench.py
@dataclass(frozen=True)
class Source:
    url: str
    raw_text: str
    cleaned_text: str

@dataclass(frozen=True)
class BenchItem:
    item_id: str                 # "test:0"
    query: str
    tags: tuple[str, ...]
    sources: tuple[Source, ...]  # 3〜5 件
    target_index: int            # sugg_idx
    dataset_revision: str
```

### 6.2 LLM クライアント

```python
# src/qigeo/llm/base.py
@dataclass(frozen=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int

@dataclass(frozen=True)
class LLMResponse:
    texts: tuple[str, ...]
    usage: Usage
    model: str
    provider: str

class LLMClient(Protocol):
    def complete(
        self, *, prompt: str, system: str | None = None,
        model: str, temperature: float, n: int, max_tokens: int,
    ) -> LLMResponse: ...
```

### 6.3 最適化アルゴリズム（Phase 5 の拡張点）

```python
# src/qigeo/optimizers/base.py
@dataclass(frozen=True)
class Document:
    text: str
    source_id: str               # "test:0:source:3"

@dataclass(frozen=True)
class OptimizationContext:
    """評価用クエリを意図的に持たない（データリーク防止）。"""
    model: str
    temperature: float
    seed: int | None = None

class Optimizer(Protocol):
    name: str
    def optimize(self, document: Document, context: OptimizationContext) -> Document: ...
```

**設計上の要点**: `OptimizationContext` に `query` フィールドを置かない。評価用クエリは `benchmarks/runner.py` のみが保持し、回答生成と評価にだけ使う。

### 6.4 評価結果

```python
@dataclass(frozen=True)
class ObjectiveScores:
    word_count: tuple[float, ...]     # 文書ごと
    position: tuple[float, ...]
    pawc: tuple[float, ...]
    invalid_citations: tuple[int, ...]
```

---

## 7. テスト方針

### 7.1 層と実行条件

| 層 | 場所 | 外部依存 | 実行 |
|---|---|---|---|
| 単体テスト | `tests/unit/` | なし（ネットワーク禁止） | 毎回 |
| 結合テスト | `tests/integration/` | Fake LLM のみ | 毎回 |
| スモーク | `tests/integration/test_smoke.py` | 1 クエリ、Fake LLM | 毎回 |
| 実 API スモーク | `experiments/` 配下の手動実行 | 実 LLM | **承認後のみ** |

### 7.2 テストの基本ルール

- **ネットワーク禁止**: 単体・結合テストは `socket` をブロックするフィクスチャで実行する。
- **決定論**: LLM はすべて `FakeLLMClient`。プロンプトの SHA-256 から出力を決定する。
- **フィクスチャは自作**: 上流の G-Eval プロンプトと GEO 手法プロンプトは Apache-2.0 なのでテストで使ってよいが、**GEO-Bench の実データ（CC BY-SA 4.0）はフィクスチャにしない**。
- **上流の値を固定**: audit §7.3 の実測値（`0.6590534330210551` 等）をゴールデン値としてテストに書く。
- **上流値と修正値を並べて検証**: 同じ入力で両方を assert するテストを必ず置く（§8.2）。

### 7.3 必須テストケース（§8.2 の 5 ケース）

| ケース | 対象 | 期待 |
|---|---|---|
| 引用が存在しない | `paper` / `legacy` 両方 | `paper`: 全 0。`legacy`: 一様分布（上流挙動の記録） |
| 複数文書が同時に引用された | `paper` / `legacy` | 文の語数を引用数で等分 |
| 同一文書が複数回引用された | `paper` / `legacy` | 各文で計上し合算 |
| 引用位置が異なる | `paper` / `legacy` | `e^{-pos/|S|}` で減衰（pos=0 が最大） |
| 不正な引用番号 | `paper` / `legacy` | `paper`: 無視し `invalid_citations` に記録。`legacy`: 0 は末尾要素に加算（バグの記録） |

### 7.4 検証コマンド

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run python tools/verify_provenance.py   # vendored ファイルの SHA-256 検証
```

---

## 8. Phase 2〜6 のタスク分解（BDD）

記法: **Given**（前提） / **When**（操作） / **Then**（期待する振る舞い）。各タスクに正常系・異常系・エッジケースを列挙する。

---

### Phase 2: 既存 OSS の取り込み

#### T2-1 上流プロヴェナンスの固定

- **成果物**: `third_party/geo_optim/UPSTREAM.md`、`third_party/geo_optim/LICENSE`、`THIRD_PARTY_NOTICES.md`、`tools/verify_provenance.py`
- **振る舞い**
  - Given 上流コミット `c9e985f` のクローン、When `tools/verify_provenance.py` を実行、Then 全 vendored ファイルの SHA-256 が `UPSTREAM.md` の記録と一致し exit 0。
  - Given 1 ファイルを改変した状態、When 同じコマンドを実行、Then exit 1 でファイル名を出力。
  - Given `third_party/geo_optim/LICENSE`、Then 上流 `LICENSE` とバイト一致（sha256 `1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6`）。
  - Given `THIRD_PARTY_NOTICES.md`、Then リポジトリ URL・コミット SHA・ライセンス名・変更の有無が記載されている。
- **データ例**: `UPSTREAM.md` の行 = `{path, upstream_path, sha256, commit, modification: "none"}`
- **受け入れ条件**: 上記 4 シナリオがテスト（`tests/unit/test_provenance.py`）でパス。

#### T2-2 客観指標の無改変取り込み

- **成果物**: `third_party/geo_optim/metrics_objective.py`、`src/qigeo/adapters/upstream_metrics.py`
- **振る舞い**
  - Given フィクスチャ文字列 `A = "Alpha beta gamma delta[1]. Epsilon zeta eta theta[2][3]. Iota kappa lambda[1].\n\nMu nu xi omicron[1, 2, 3]."`、When `impression_wordpos_count_simple(extract_citations_new(A), 5)`、Then `[0.6590534330210551, 0.1704732834894724, 0.1704732834894724, 0.0, 0.0]`。
  - Given 引用を含まない応答、When 同上、Then `[0.2, 0.2, 0.2, 0.2, 0.2]`（上流挙動の記録）。
  - Given 引用 `[0]` のみの応答、Then 5 番目の要素が `1.0`（上流のバグの記録）。
  - Given `[1, 2, 3]` 形式の引用、Then 引用として認識されない（空リスト）。
  - Given 引用番号 `[7]`（n=5）、Then 例外にならず一様分布を返す。
  - Given 上流 `src/utils.py`、Then `metrics_objective.py` の 6 関数の関数本体が一致する（AST 比較）。差分は import 行のみ。
- **受け入れ条件**: 上記 6 シナリオがパス。各テストの docstring に「上流挙動の記録であり、正しさの主張ではない」と明記。

#### T2-3 プロンプト資産の取り込み

- **成果物**: `third_party/geo_optim/prompts/answer_prompt.txt`、`.../geo_methods/*.txt`（9 件）、`.../geval/*.txt`（7 件）、`src/qigeo/adapters/upstream_prompts.py`、`third_party/geo_optim/reference/*.py`
- **振る舞い**
  - Given `prompts/geo_methods/`、Then 9 ファイルが存在し、各ファイルに `{summary}` が 1 個ずつ含まれる。
  - Given 各プロンプトファイルの内容、When 上流 `reference/geo_functions.py` のソースと照合、Then 部分文字列として存在する（抽出ミスがない）。
  - Given `prompts/geval/`、Then 7 ファイルが上流 `geval_prompts/*.txt` とバイト一致（SHA-256 比較）。
  - Given `prompts/answer_prompt.txt`、Then `{query}` と `{source_text}` の 2 個のプレースホルダを持つ。
  - Given 存在しない手法名、When `load_geo_method_prompt("unknown")`、Then `KeyError` と利用可能な手法名の一覧。
- **データ例**: `geo_methods/statistics_addition.txt` = `stats_optimization_mine` の user_prompt（`{summary}` を含む）
- **受け入れ条件**: 9 手法 + 7 観点 + 1 回答プロンプト = 17 ファイルの検証テストがパス。

#### T2-4 除外の記録と上流統合ドキュメント

- **成果物**: `docs/upstream-integration.md`
- **振る舞い**
  - Given `documents/plan.md` §6 の 8 機能、Then それぞれに「再利用 / 改修 / 再実装 / 除外」の判定と理由が書かれている。
  - Given 除外した 5 ファイル、Then それぞれの除外理由と代替実装先が書かれている。
  - Given vendored ファイル一覧、Then 取得元 URL・コミット・ライセンス・変更履歴が追跡可能である。
- **受け入れ条件**: 8 機能 × 判定表、除外ファイル表、vendored ファイル表の 3 つが揃っている。

---

### Phase 3: 実行環境の整備

#### T3-1 プロジェクト設定と依存固定

- **成果物**: `pyproject.toml`、`uv.lock`、`.python-version`
- **振る舞い**
  - Given クリーンなクローン、When `uv sync --locked`、Then exit 0。
  - Given インストール済み環境、When `uv run python -c "import qigeo"`、Then exit 0。
  - Given `pyproject.toml`、Then `requires-python = ">=3.12,<3.13"`。
  - Given `uv run ruff check .`、Then 違反 0 件。
  - Given `uv run pytest -q`、Then 全テストがパス。
- **受け入れ条件**: 5 コマンドがすべて成功。

#### T3-2 LLM クライアントの抽象化

- **成果物**: `src/qigeo/llm/base.py`、`openai_client.py`、`fake.py`
- **振る舞い**
  - Given `FakeLLMClient`、When 同じプロンプトで 2 回 `complete()`、Then 同一の出力（決定論）。
  - Given `FakeLLMClient`、When `n=5`、Then 5 本の出力を返す。
  - Given `OpenAICompatibleClient(base_url=...)`、Then 任意の OpenAI 互換エンドポイントに送れる（プロバイダー非依存）。
  - Given `OPENAI_API_KEY` 未設定、When クライアントを生成、Then `MissingApiKeyError` を送出しメッセージに環境変数名を含む。
  - Given 429 を 1 回返すモック、When `complete()`、Then リトライして成功し、`usage` が返る。
  - Given 400 を返すモック、When `complete()`、Then リトライせず即エラー。
  - Given 3 回連続で 500 を返すモック、Then 3 回で打ち切り `LLMRequestError`。
- **受け入れ条件**: 7 シナリオのテストがパス。

#### T3-3 LLM キャッシュ

- **成果物**: `src/qigeo/llm/cache.py`
- **振る舞い**
  - Given キャッシュ有効、When 同一 (provider, model, prompt, system, temperature, n, max_tokens) で 2 回呼ぶ、Then 2 回目の API 呼び出し回数は 0。
  - Given `temperature` だけ変えた、Then 別エントリとして保存される。
  - Given キャッシュファイルの最終行が途中で切れている、When 読み込み、Then その行をスキップして続行し警告を出す。
  - Given 書き込み中に異常終了、Then 一時ファイル + rename で既存キャッシュが壊れない。
- **受け入れ条件**: 4 シナリオのテストがパス。キャッシュは `experiments/.cache/llm_cache.jsonl`（gitignore）。

#### T3-4 実験マニフェストとログ

- **成果物**: `src/qigeo/manifest.py`（または `benchmarks/runner.py` 内）、`experiments/<run_id>/manifest.json`
- **振る舞い**
  - Given ランナーを 1 回実行、Then `manifest.json` に `run_id`, `started_at`, `finished_at`, `git_sha`, `dirty`, `python_version`, `uv_lock_sha256`, `upstream_commit`, `dataset_id`, `dataset_revision`, `config`, `model`, `temperature`, `n`, `seed`, `usage_total`, `cost_usd`, `wall_time_sec` が揃っている。
  - Given 作業ツリーに未コミット変更がある、Then `dirty: true`。
  - Given 実行が途中で失敗、Then `manifest.json` に `error` フィールドが書かれ、部分結果が残る。
  - Given `FakeLLMClient`、Then `cost_usd = 0.0`。
- **受け入れ条件**: 4 シナリオのテストがパス。

---

### Phase 4: 評価基盤の構築

#### T4-1 GEO-Bench データセットローダー

- **成果物**: `benchmarks/datasets/geobench.py`
- **振る舞い**
  - Given `split="test"`、When `load_geobench()`、Then 1,000 件の `BenchItem` が返る。
  - Given 全件、Then `sources` の件数は 3〜5 件（実測: 5 件が 997 行、4 件が 2 行、3 件が 1 行）。
  - Given 全件、Then すべての `target_index` が `len(sources)` 未満である（実測: 違反 0 件）。
  - Given `limit=3, seed=42`、When 2 回実行、Then 同じ 3 件が同じ順で返る（再現性）。
  - Given `seed=43`、Then `seed=42` とは異なる 3 件。
  - Given `split="val"`、Then `ValueError`（`sources` を持たない split である旨）。
  - Given ネットワーク不通、Then 明示的なエラー（`DatasetUnavailableError`）で、ローカルキャッシュがあればそれを使う。
  - Given `item_id`、Then `"test:<行番号>"` 形式で一意。
- **データ例**: `BenchItem(item_id="test:0", query="mention the names of any 3 famous folklore sports in karnataka state", target_index=3, sources=5 件)`
- **受け入れ条件**: 8 シナリオのテストがパス（ネットワーク無しのテストではローカルキャッシュを使用）。

#### T4-2 固定プールでの回答生成

- **成果物**: `benchmarks/evaluators/answer_generator.py`
- **振る舞い**
  - Given 5 文書、When `build_answer_prompt(item)`、Then プロンプトに `### Source 1:` 〜 `### Source 5:` が 1 回ずつ現れ、`{query}` が埋まっている。
  - Given 3 文書の行（行 988）、Then `### Source 1:` 〜 `### Source 3:` のみで、`### Source 4:` は現れない。
  - Given `n=5`、When `generate_answers(item, llm=..., n=5)`、Then 5 本の回答が返る。
  - Given 回答、Then 元の `item_id` と `target_index` を保持している。
  - Given このモジュール、Then `requests` / `trafilatura` / `readabilipy` / `bs4` を import していない（検索を行わないことの機械検証）。
  - Given LLM が引用なしの回答を返す、Then そのまま保持する（評価側で 0 になる）。
- **受け入れ条件**: 6 シナリオのテストがパス。

#### T4-3 引用抽出

- **成果物**: `benchmarks/evaluators/citation.py`
- **振る舞い**
  - Given `"Alpha beta gamma[1]. Delta epsilon[2][3]."`、When `extract_citations(text)`、Then 文 1 に `[1]`、文 2 に `[2, 3]`。
  - Given 引用なしの応答、Then 空。
  - Given `[1, 2, 3]` 形式、Then 修正版は `[1, 2, 3]` を認識（レガシー版は `[]`）。
  - Given `[0]`、Then 修正版は不正引用として記録し無視。
  - Given `[7]`（n=5）、Then 無視し `invalid_citations` に記録。
  - Given 同一文書が 3 文で引用、Then 3 文分すべてが記録される。
  - Given 引用位置が異なる 2 応答、Then 文の index が保持され、順序が保存される。
  - Given 全角括弧 `【1】`、Then 認識しない（仕様として記録。将来課題）。
- **受け入れ条件**: 8 シナリオのテストがパス。

#### T4-4 客観指標（論文準拠版）

- **成果物**: `benchmarks/metrics/objective.py`、`tests/unit/test_objective_metrics.py`
- **振る舞い**
  - Given フィクスチャ `A`（`|S|=4`, `Σ|s|=38`）、When `word_count_impression(A, n_sources=5)`、Then `[0.5, 0.25, 0.25, 0.0, 0.0]`（論文式 (2) + 修正版引用抽出。`|s|` は nltk の全トークン数、文 4 の `[1, 2, 3]` を 3 引用として等分）。
  - Given 同 `A`、When `pawc(A, n_sources=5)`、Then `[0.37197844286717086, 0.16244396099623123, 0.16244396099623123, 0.0, 0.0]`（論文式 (3)）。
  - 注（2026-12-20 レビュー修正）: 初版の期待値（wc `[0.394737, 0.144737, 0.144737, 0.0, 0.0]`、pawc `[0.322256, 0.112721, 0.112721, 0.0, 0.0]`）は上流の引用抽出（`[1, 2, 3]` を認識しない）で計算したものだった。E9 の修正版引用抽出が文 4 の `[1, 2, 3]` を認識するため、論文準拠モードの期待値を上記に修正した。上流互換モードの期待値 `[0.6590534330210551, 0.1704732834894724, 0.1704732834894724, 0.0, 0.0]` は変更しない。
  - Given 同 `A`、When `legacy_upstream` モード、Then `[0.6590534330210551, 0.1704732834894724, 0.1704732834894724, 0.0, 0.0]`（上流値。**値が異なることを明示的に assert**）。
  - Given 引用なし、Then `paper` は全 0。
  - Given 1 文だけの応答（`|S|=1`）、Then `e^{-0/1} = 1` で減衰なし。
  - Given 複数文書が同時に引用、Then 文の語数を引用数で等分。
  - Given `pos_index_base` を 1 に設定、Then 指数の分子が 1 始まりになる（論文の `pos(s)` の定義が不明なため切替可能にする）。
  - Given 語数定義、Then `paper` は全トークン数、`legacy` は 3 文字以上のみ（切替可能）。
- **受け入れ条件**: 8 シナリオのテストがパス。audit §7.3 の実測値と一致。

#### T4-5 主観指標（G-Eval）の再実装

- **成果物**: `benchmarks/metrics/subjective.py`
- **振る舞い**
  - Given `FakeLLMClient` が `"4"` を返す、When `score(item, answer, source_index=0, metric="relevance_detailed")`、Then スコア `4.0`。
  - Given 同一入力で 2 回呼ぶ、Then 2 回目は LLM 呼び出し 0 回（キャッシュ）。
  - Given LLM が数値でない出力、Then 1 回再試行し、それでも失敗なら `None` を記録して平均から除外。
  - Given 7 観点、Then `relevance_detailed` / `influence_detailed` / `uniqueness_detailed` / `subjpos_detailed` / `subjcount_detailed` / `follow_detailed` / `diversity_detailed` の 7 プロンプトが使われる。
  - Given `source_index=2`、Then プロンプト内の `[1]` が `[3]` に置換される（上流の置換規則を再現）。
  - Given スコアリング方式、Then `parse` 方式（既定）と `logprob` 方式（対応モデルのみ）を設定で切替できる。
- **受け入れ条件**: 6 シナリオのテストがパス。
- **注意**: 7 観点 × 5 文書 × 5 回答 = 175 呼び出し/クエリ。費用が大きいので既定は無効（`subjective.enabled: false`）とする。

#### T4-6 派生指標

- **成果物**: `benchmarks/metrics/derived.py`
- **振る舞い**
  - Given baseline `[0.1, 0.2, 0.3]` と optimized `[0.1, 0.25, 0.2]`、When `win_tie_rate`、Then `2/3`（`>=` を同等以上と数える）。
  - Given 同上、When `downside_risk`、Then 負の差分のみを集計した値。
  - Given 同上、When `worst_case_performance`、Then 最大の下落幅。
  - Given 同上、When `mean_gain`、Then 相対改善の平均。
  - Given 分母が 0、Then `nan` ではなく `None` を返し理由を記録。
- **受け入れ条件**: 5 シナリオのテストがパス。**定義式の出典が未確定（U5）のため、実装前に確認が必要**。

#### T4-7 実行費用・時間の記録

- **成果物**: `configs/pricing.yaml`、`benchmarks/metrics/derived.py` の `execution_cost`
- **振る舞い**
  - Given `FakeLLMClient`、Then `cost_usd = 0.0`、`wall_time_sec > 0`。
  - Given `pricing.yaml` に単価が無いモデル、Then `cost_usd = None` と警告。
  - Given 実行結果、Then クエリ単位の費用と全体の費用が `results.jsonl` に記録される。
- **受け入れ条件**: 3 シナリオのテストがパス。

#### T4-8 引用率（Citation Rate）

- **成果物**: `benchmarks/metrics/citation_rate.py`（または `objective.py` 内）
- **振る舞い**
  - Given 5 本の回答のうち 3 本で対象文書が引用されている、Then `citation_rate = 0.6`。
  - Given どの回答でも引用されていない、Then `0.0`。
  - Given 5 本すべてで引用、Then `1.0`。
  - Given 引用が不正番号（`[0]`, `[7]`）のみ、Then 引用されていないものとして扱う。
  - Given 文書数が 3 件の行（行 988）、Then 対象 `target_index` が 0〜2 の範囲で正しく判定される。
  - Given 回答が空、Then `citation_rate` の分母は 0 にならず、対象クエリを `skipped` として記録する。
- **受け入れ条件**: 6 シナリオのテストがパス。

---

### Phase 5: アルゴリズム拡張インターフェース

#### T5-1 Optimizer インターフェースとデータリーク防止

- **成果物**: `src/qigeo/optimizers/base.py`
- **振る舞い**
  - Given `Optimizer` プロトコル、Then `optimize(document, context)` の引数に評価用クエリが含まれない（`inspect.signature` で検証）。
  - Given `OptimizationContext`、Then `query` という名前のフィールドが存在しない（`dataclasses.fields` で検証）。
  - Given ランナーが Optimizer を呼ぶ、When 呼び出し引数をキャプチャ、Then 評価クエリ文字列が含まれない。
  - Given 実 LLM を使う Optimizer、When 送信プロンプトをキャプチャ、Then 評価クエリ文字列が含まれない。
- **受け入れ条件**: 4 シナリオのテストがパス。**これは §9 の「評価用クエリのデータリークを防止」の受け入れ条件である**。

#### T5-2 オプティマイザレジストリ

- **成果物**: `src/qigeo/optimizers/registry.py`
- **振る舞い**
  - Given `@register_optimizer("identity")`、When `get_optimizer("identity")`、Then インスタンスが返る。
  - Given 未登録名、When `get_optimizer("unknown")`、Then `KeyError` と登録済み一覧。
  - Given 同じ名前で 2 回登録、Then `ValueError`。
  - Given `list_optimizers()`、Then `identity` / `original_geo_*`（9 件） / `generic_llm` / `qi_geo` が列挙される。
- **受け入れ条件**: 4 シナリオのテストがパス。

#### T5-3 Identity オプティマイザ

- **成果物**: `src/qigeo/optimizers/identity.py`
- **振る舞い**
  - Given 任意の文書、When `optimize`、Then 出力 `text` が入力と完全一致。
  - Given 実行、Then LLM 呼び出し回数が 0。
- **受け入れ条件**: 2 シナリオのテストがパス。

#### T5-4 Original GEO オプティマイザ（9 手法）

- **成果物**: `src/qigeo/optimizers/original_geo.py`、`src/qigeo/adapters/code_fence.py`
- **振る舞い**
  - Given `FakeLLMClient` が `` ```\nUpdated text\n``` `` を返す、Then 抽出結果は `"Updated text"`。
  - Given フェンスなしの出力、Then そのまま返す。
  - Given `"Updated ..."` で始まる出力、Then 1 行目を除去（上流挙動）。
  - Given 空の出力、Then 元の文書を返す（上流挙動）。
  - Given 9 手法名、Then それぞれのプロンプトが `third_party/geo_optim/prompts/geo_methods/` から読み込まれ、`{summary}` が文書テキストで埋まる。
  - Given `seo_optimize_mine2`、Then 上流と同じプロンプトが使われる。
- **受け入れ条件**: 6 シナリオのテストがパス。

#### T5-5 Generic LLM と QI-GEO スタブ

- **成果物**: `src/qigeo/optimizers/generic_llm.py`、`src/qigeo/optimizers/qi_geo/`（E15 時点は単一ファイル `qi_geo.py` のスタブ。QI-GEO 本体は後続フェーズでパッケージ化）
- **振る舞い**
  - Given `GenericLlmOptimizer`、Then 一般的な LLM 最適化プロンプトで文書を書き換える。
  - Given `QiGeoOptimizer`、When `optimize`、Then `NotImplementedError`（"QI-GEO is out of scope for this phase"）。
  - Given `QiGeoOptimizer` のクラス定義、Then `query` を受け取るメソッドが存在しない。
- **受け入れ条件**: 3 シナリオのテストがパス。

---

### Phase 6: 動作確認および再現性検証

#### T6-1 スモークテスト（Fake LLM、費用 0）

- **成果物**: `configs/smoke.yaml`、`tests/integration/test_smoke.py`
- **振る舞い**
  - Given `configs/smoke.yaml`（1 クエリ、5 文書、identity + original_geo 1 手法、Fake LLM）、When `uv run python benchmarks/runner.py --config configs/smoke.yaml`、Then exit 0 で `experiments/<run_id>/manifest.json` と `results.jsonl` が生成される。
  - Given 実行中、Then 外部ネットワークアクセスが 0 回。
  - Given 結果、Then `§10` の 8 ステップ（読み込み→回答生成→最適化→回答生成→引用抽出→指標算出→比較→保存）のそれぞれに対応するレコードがある。
  - Given `FakeLLMClient`、Then 同一設定で 2 回実行すると `results.jsonl` が一致する（`run_id` と時刻を除く）。
- **受け入れ条件**: 4 シナリオのテストがパス。

#### T6-2 実 LLM による最小スモーク（承認必須）

- **成果物**: 費用見積りレポート（実行前）、`docs/reproduction-protocol.md`（実行後）
- **振る舞い**
  - Given 1 クエリ・5 文書・identity + 1 手法・回答 5 本、When 費用を見積もる、Then モデル単価 × トークン数で算出した見積りを提示する。
  - Given ユーザー承認なし、Then 実行しない。
  - Given 承認あり、Then 実行し `manifest.json` に実費用を記録する。
- **受け入れ条件**: 見積りが提示され、承認が記録されている。
- **見積りの前提（未確定）**: モデルと単価は `configs/pricing.yaml` に依存する。

#### T6-3 再現性検証

- **成果物**: `docs/reproduction-protocol.md`
- **振る舞い**
  - Given 同一 manifest（モデル、温度、シード、データセット revision、上流コミット）、Then 手順を再実行して同じ指標が得られることを確認する。
  - Given Fake LLM、Then 完全一致。
  - Given 実 LLM（temperature > 0）、Then 一致しないことを記録し、分散の程度を報告する。
- **受け入れ条件**: 手順書に再現に必要な全条件が記載されている。

#### T6-4 README とドキュメントの更新

- **成果物**: `README.md`（セットアップ・実行方法の追記）、`docs/reproduction-protocol.md`
- **振る舞い**
  - Given 新規の開発者、When README の手順に従う、Then スモークテストが完走する。
  - Given README、Then 原論文・上流実装との差異が明文化されている（§12 DoD）。
- **受け入れ条件**: DoD の全項目にチェックが付く。

---

## 9. リスク

| # | リスク | 影響 | 確度 | 対策 |
|---|---|---|---|---|
| R1 | データセット CC BY-SA 4.0 の ShareAlike がリポジトリ全体に波及 | 中 | 低（コミットしなければ回避可） | データセットの内容をコミットしない。テストフィクスチャは自作。`experiments/` を gitignore |
| R2 | データセットの第三者 Web コンテンツの権利関係が不明 | 中 | 中 | 研究目的のローカル利用にとどめ、再配布しない。社内法務確認を推奨（未確定事項 U3） |
| R3 | 上流の未メンテナンス（最終コード更新 2025-01） | 低 | 高 | vendoring で隔離。上流の更新を前提にしない |
| R4 | 主観指標の G-Eval が新 SDK で再現できない | 中 | 中 | `parse` 方式を既定にし、`logprob` 方式は任意 |
| R5 | 上流指標と論文式の差により、論文 Table 1 と直接比較できない | 中 | 高 | 2 系統を並存させ、差異をドキュメント化（§8.2） |
| R6 | nltk のバージョン差でトークン化が変わり指標が変わる | 中 | 中 | `uv.lock` で固定し、ゴールデンテストで検出 |
| R7 | Python 3.12 と現行環境（3.15.2）の差 | 低 | 中 | `uv` で 3.12 を固定。CI も 3.12 |
| R8 | 初回 87.6 MB のデータセットダウンロード | 低 | 高 | ローカルキャッシュ。テストはキャッシュ利用 |
| R9 | 主観評価の費用（175 呼び出し/クエリ） | 高 | 高 | 既定で無効。有効化時は費用見積りを必須にする |
| R10 | 上流のライセンスに著作権者名が無い | 低 | 中 | git 履歴と BibTeX から帰属を記載し、`UPSTREAM.md` に注記 |
| R11 | 除外した `search_try.py` の代替（検索）を将来必要とする場合 | 中 | 低 | 固定プール評価を主とし、実サービス検証は別フェーズ（README §4.3） |
| R12 | `datasets` ライブラリの API 変更 | 低 | 低 | バージョン固定。ローダーを薄く保つ |

---

## 10. 未確定事項（ユーザー判断が必要）

| # | 未確定事項 | 選択肢 | 推奨 |
|---|---|---|---|
| U1 | ExtendedGEOBench の入手可否 | (a) 使わない (b) 著者に問い合わせる | (a)。公開されていない（audit §15） |
| U2 | 論文の `pos(s)` が 0 始まりか 1 始まりか | (a) 0 始まり (b) 1 始まり | (a)。実装が 0 始まり。設定で切替可にする |
| U3 | データセットの第三者コンテンツの権利 | (a) 研究目的のローカル利用のみ (b) 法務確認 | (a) で進め、必要なら (b) |
| U4 | リポジトリのライセンス方針 | (a) 社内専有のまま (b) Apache-2.0 | (a) のまま。`third_party/` のみ Apache-2.0 |
| U5 | 派生指標（WTR / WCP / DR / Mean Gain）の定義式 | 出典論文の式を確認 | **確定**: IF-GEO（Zhou et al., Findings of ACL 2026, https://aclanthology.org/2026.findings-acl.1373.pdf）の式(1)(2)(6)(7)(8) に従う。`Δv_i = v(D', q_i) − v(D, q_i)`、`Mean Gain = (1/m) Σ Δv_i`、`WCP = min_i Δv_i`、`DR = (1/m) Σ min(0, Δv_i)^2`、`WTR = (1/m) Σ I(Δv_i ≥ 0)`。QI-GEO 論文（arXiv:2609.27845）は同定義を [13] として引用している |
| U6 | 評価用 LLM の選定 | 任意 | 未確定。費用に直結する |
| U7 | API 予算の上限 | 任意 | 未確定。T6-2 の前に必要 |
| U8 | `documents/` と `docs/` のディレクトリ名の不一致 | (a) 両方残す (b) `docs/` に統一 | (a) 現状維持（`documents/plan.md` を移動しない） |
| U9 | 主観指標の既定 | (a) 無効 (b) 有効 | (a)。費用が大きい |
| U10 | スモークテスト用のデータセットフィクスチャ | (a) コミットしない (b) 数件をコミット | (a)。CC BY-SA の波及を避ける |
| U11 | `README.md` §5 のうち `plan.md` §8.2 に無い 3 指標（Mention Rate / Factual Accuracy / Semantic Preservation）の扱い | (a) 今回のスコープ外として README に注記 (b) 実装する | (a)。Factual Accuracy と Semantic Preservation は LLM 審判または埋め込み類似度が必要で費用と定義の両面で未確定 |

---

## 11. Definition of Done との対応

| `documents/plan.md` §12 の項目 | 担当タスク |
|---|---|
| 上流リポジトリのソースコード調査が完了している | Phase 0 完了（`docs/upstream-audit.md`） |
| 取り込み方式と採用理由が記録されている | Phase 1 完了（`docs/adr/0001-upstream-integration.md`） |
| 上流のコミットハッシュが固定されている | T2-1 |
| ライセンスと著作権表示が維持されている | T2-1 |
| 依存関係が固定されている | T3-1 |
| GEO-Bench を読み込める | T4-1 |
| 未最適化ベースラインを実行できる | T5-3, T6-1 |
| 既存 GEO 手法を実行できる | T5-4, T6-1 |
| 引用率および評価指標を算出できる | T4-3, T4-4, T4-8 |
| 独自アルゴリズムを追加できる | T5-1, T5-2, T5-5 |
| 評価用クエリのデータリークを防止できる | T5-1 |
| 単体テストが通過している | 全タスク（§7.4 の検証コマンド） |
| 実験条件と結果を保存できる | T3-4, T4-7 |
| README にセットアップと実行方法が記載されている | T6-4 |
| 原論文・上流実装との差異が明文化されている | T2-4, T4-4, T6-4 |

DoD 15 項目の達成状況・根拠・既知の制約は `docs/dod-checklist.md` を参照（E21 / T6-4 で確認）。

---

## 12. 承認ゲート

以下は 2026-12-20 にユーザー承認済み（承認ゲート通過）。

1. **統合方式**: 選択的 Vendoring + Adapter（ADR 0001）
2. **取り込み対象**: §2.1 / §2.2 の表（無改変で保存する 3 資産）
3. **除外対象**: §2.4 の 5 項目
4. **データセットをリポジトリにコミットしない方針**（CC BY-SA 4.0 の隔離）
5. **未確定事項 U1〜U11 の扱い**（§10 の推奨値で承認。U5 は §10 の出典で確定）
6. **Phase 2〜6 のタスク分解**（§8。実行順序は `documents/schedule.md` に従う）

補足:
- 有料 API 実行の事前承認は不要（ユーザー判断 2026-12-20）。ただし実行前に想定費用を報告に含める。
- T2-2 の AST 一致検証のため、上流 `src/utils.py` の参照コピーを §2.1 に追加した。
- ランナー（`benchmarks/runner.py`）は §8 に独立タスクが無かったため、`documents/schedule.md` の E17 で T3-4 / T4-7 とあわせて実施する。

承認後、Phase 2 から順に実装する。

---

## 13. 関連ドキュメント

- `documents/plan.md`（統合計画）
- `README.md`（研究目的・評価指標・制約）
- `docs/upstream-audit.md`（Phase 0 調査）
- `docs/adr/0001-upstream-integration.md`（Phase 1 決定）
- `docs/upstream-integration.md`（Phase 2 で作成）
- `docs/reproduction-protocol.md`（Phase 6 で作成）
