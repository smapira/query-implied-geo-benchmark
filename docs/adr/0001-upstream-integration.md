# ADR 0001: GEO-optim/GEO の統合方式

| 項目 | 値 |
|---|---|
| ステータス | **Accepted**（2026-12-20 承認済み） |
| 日付 | 2026-12-20 |
| 決定者 | product-manager ロール（最終承認: プロジェクトオーナー） |
| 関連 | `documents/plan.md` §3, §5, §6, §13 / `docs/upstream-audit.md` |
| 上流コミット | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888`（コード最終更新 `7102d71`） |

---

## 1. コンテキスト

`documents/plan.md` §5 は、Fork / Submodule / Vendoring / Adapter / Reimplementation の 5 方式を比較し、Vendoring + Adapter を第一候補として根拠を示すことを求めている。

Phase 0 調査（`docs/upstream-audit.md`）で判明した事実が判断を左右する。

| # | 事実 | 統合方式への影響 |
|---|---|---|
| F1 | 上流は 5 ファイル・864 行。パッケージング（`pyproject.toml`）も `__init__.py` もない | そのままでは依存パッケージとして import できない |
| F2 | `src/` の import はフラット（`from utils import ...`）で、`cwd=src/` を前提とする | Submodule / Adapter でそのまま使うことはできない |
| F3 | 上流は `openai<1.0.0` の旧 API を使い、モデル名もハードコード（`gpt-3.5-turbo-16k` 等） | 現行 SDK への移行が必須 |
| F4 | 上流の検索パイプラインは Google を直接スクレイプする（Issue #5 で破綻済み） | 使えない。廃棄対象 |
| F5 | 上流はデータセットの `sources` を参照しない（Issue #4 未解決） | 評価基盤は自前で作るしかない |
| F6 | 再利用価値があるのは「9 個の手法プロンプト」「客観指標 4 関数」「G-Eval プロンプト 7 ファイル」の 3 つ | この 3 つを選別して取り込むのが合理的 |
| F7 | 客観指標は論文式と一致しない。主観指標はデッドコード | 上流を「正解」として固定し、修正版を別に持つ必要がある |
| F8 | 上流は Apache-2.0、データセットは CC BY-SA 4.0 | 取り込み時に帰属表示と改変の明示が必要 |
| F9 | 上流の最終コード更新は 2025-01-19、Issue への応答なし | 上流の改善を前提にした設計はしない |

---

## 2. 決定の評価軸

| 軸 | 重み | 理由 |
|---|---|---|
| A. 上流との差分が追跡できるか | 高 | 原論文との互換性を検証するため（§3） |
| B. ライセンス遵守が機械的に検証できるか | 高 | Apache-2.0 の帰属・変更明示、CC BY-SA の隔離 |
| C. 修正した評価関数と上流実装の結果を区別できるか | 高 | §8.2 の明示要求 |
| D. 特定の LLM プロバイダーに依存しないか | 高 | §3 の基本方針 |
| E. 上流の更新を追うコスト | 中 | F9 より更新頻度は低いと想定 |
| F. リポジトリの再現性（依存固定） | 高 | §12 Definition of Done |
| G. 学習コスト・保守コスト | 中 | 864 行と小規模 |

---

## 3. 選択肢の比較

### 3.1 比較表

| 方式 | 概要 | 評価 | 判定 |
|---|---|---|---|
| **Fork** | リポジトリ全体をフォーク | 864 行のうち再利用したいのは約 3 割（指標 6 関数 92 行 + 手法プロンプト 151 行 = 約 243 行）。残り（スクレイピング、デッドコード、Gradio アプリ、紹介サイト）を抱え込む。Apache-2.0 なので可能だが、`openai<1.0` や旧 Google スクレイピングを維持する義務はない。本リポジトリは社内非公開（README §10）なので公開フォークはそもそもできない | ✗ 不採用 |
| **Submodule** | 上流を外部依存として参照 | 上流に `pyproject.toml` も `__init__.py` もないため、依存パッケージとして `pip install` できない。`sys.path` 操作で無理に使うと F2 のフラット import に引きずられ、自前コードの構造を上流に合わせる必要が出る。また、`cwd=src/` 前提で相対パスに依存しており、ハードコードされたモデル名・APIキーの import 時評価も避けられない | ✗ 不採用 |
| **Vendoring（選択的）** | 必要なファイル・関数だけを取り込む | 再利用したい 3 資産を無改変で保存し、帰属と改変を機械的に検証できる（A, B）。上流の壊れた部分を持ち込まない | ✓ **採用** |
| **Adapter** | 上流実装をラッパー経由で利用 | 上流の関数シグネチャ（`f(summary: str) -> str`、`impression_*(sentences, n=5)`）はそのまま使える。LLM 呼び出しとデータ供給を差し替えれば、上流のプロンプトと指標を活かせる | ✓ **採用** |
| **Reimplementation** | 必要な機能のみ再実装 | 9 個の手法プロンプトを再実装すると、原論文との同一性が担保できない（A が悪化）。§13「既存のソースコードで実現可能な機能を独自に再実装することは避けること」に反する | △ **限定採用**（上流が壊れている箇所のみ） |

### 3.2 不採用理由の補足

- **Fork 不採用の決め手**: 本リポジトリは社内非公開（README §10）。フォークは公開前提の運用であり、運用と矛盾する。加えて上流の 7 割は使わない。
- **Submodule 不採用の決め手**: F1（パッケージングなし）と F2（フラット import・`cwd` 依存）。Submodule にすると、上流の制約を自前コードに持ち込むことになる。また上流の依存（`trafilatura` / `readabilipy` / `beautifulsoup4`）をインストールせざるを得ず、使わない依存のライセンス面を抱え込む。
- **Reimplementation を全面採用しない決め手**: 手法プロンプト（1 つあたり数百文字の日本語/英語プロンプト）を書き起こすと、上流の表現との差異が生じ、再現実験の意味がなくなる。

---

## 4. 決定

> **選択的 Vendoring（無改変・プロヴェナンス付き）＋ Adapter（薄いラッパー）を採用する。**
>
> 取り込むのは「手法プロンプト」「客観指標」「G-Eval プロンプト」の 3 資産のみ。
> 検索パイプライン・旧 OpenAI SDK 呼び出し・オーケストレーション・リーダーボードアプリ・紹介サイトは**持ち込まない**。
> 評価基盤・LLM クライアント・データセットローダーは**自前で実装する**。

### 4.1 ファイル単位の判定

| 上流ファイル | 判定 | 取り込み先 / 代替 | 理由 |
|---|---|---|---|
| `src/utils.py` の客観指標 6 関数（`get_num_words`, `extract_citations_new`, `impression_word_count_simple`, `impression_pos_count_simple`, `impression_wordpos_count_simple`, `impression_para_based`） | **Vendoring（無改変）** | `third_party/geo_optim/metrics_objective.py` | 上流の挙動を固定し、修正版と区別して比較するため（§8.2） |
| `src/utils.py` の `impression_subjective_impression` と 7 ラッパー | **再実装** | `benchmarks/metrics/subjective.py` | 176 行目の無条件 return でデッドコード。再利用不能（F7） |
| `src/utils.py` の `get_answer` / `check_summaries_exist` | **除外** | `benchmarks/evaluators/answer_generator.py` | キャッシュ付き検索呼び出しに結合している（F5） |
| `src/geo_functions.py` の 9 個のプロンプトテンプレート | **Vendoring（抽出して保存）** | `third_party/geo_optim/prompts/geo_methods/*.txt` | 再利用価値が最も高い（F6） |
| `src/geo_functions.py` の `call_gpt` / `get_summary` | **Adapter（ロジック移植）** | `src/qigeo/adapters/code_fence.py` | プロンプト以外の価値はフェンス抽出ロジックだけ。旧 SDK は使えない |
| `src/geo_functions.py` 全体（参照用） | **Vendoring（無改変・import しない）** | `third_party/geo_optim/reference/geo_functions.py` | 抽出したプロンプトが上流の部分文字列であることをテストで照合するため |
| `src/generative_le.py` の `query_prompt` | **Vendoring（抽出）** | `third_party/geo_optim/prompts/answer_prompt.txt` | 回答生成プロンプトは論文の再現に必要 |
| `src/generative_le.py` の `generate_answer` | **再実装** | `benchmarks/evaluators/answer_generator.py` | モデル固定、プロバイダー依存、プロンプトの 1 箇所のみ再利用 |
| `src/search_try.py` 全体 | **除外** | — | Google スクレイピングは利用規約・再現性・信頼性のすべてで不可（Issue #5）。固定プール評価の要件に反する |
| `src/run_geo.py` 全体 | **除外** | `benchmarks/runner.py` | ライブ検索前提で、固定プール評価に使えない（F5） |
| `src/global_cache.json` | **除外** | — | サンプル 1 件の空キャッシュ |
| `geval_prompts/*.txt`（7 ファイル） | **Vendoring（無改変）** | `third_party/geo_optim/prompts/geval/` | そのまま使える。Issue #2 で追加された正規版 |
| `GEO-Bench/leaderboard/*` | **除外** | — | Gradio アプリ。評価ロジックは含まず、参照用の `leaderboard.jsonl` は上流の結果値 |
| `docs/`（紹介サイト） | **除外** | — | Nerfies テンプレート（CC BY-SA 4.0）由来。取り込む理由がない |
| `LICENSE` | **Vendoring（無改変）** | `third_party/geo_optim/LICENSE` | Apache-2.0 の義務 |

### 4.2 上流コードを修正する場合の原則

1. **vendored ファイルは一切改変しない。** 改変が必要な場合は、自前のモジュールを別に作り、そこに書く。
2. 上流のバグ（§12）を直した実装は `benchmarks/metrics/` に置き、**テストで上流値と修正値の両方を固定する**。
3. 実行時には「上流互換モード（`legacy_upstream`）」と「論文準拠モード（`paper`）」を設定で切替できるようにする。
4. すべての vendored ファイルについて、取得元 URL・コミット SHA・SHA-256・変更の有無を `third_party/geo_optim/UPSTREAM.md` に記録する。

### 4.3 プロヴェナンスの固定

```text
third_party/geo_optim/
├── LICENSE                      # 上流 LICENSE とバイト一致（sha256 1eb85fc9…）
├── UPSTREAM.md                  # URL, commit c9e985f…, 取得日, ファイル別 sha256, 変更の有無
├── reference/
│   ├── geo_functions.py         # 上流 src/geo_functions.py とバイト一致（sha256 215917e9…）
│   ├── generative_le.py         # 上流 src/generative_le.py とバイト一致（sha256 1a2a1c66…）
│   └── utils.py                 # 上流 src/utils.py とバイト一致（sha256 569baf80…）。AST 一致検証用
├── metrics_objective.py         # 上流 src/utils.py の関数本体を無改変で抜き出し（差分は import 行のみ）
└── prompts/
    ├── answer_prompt.txt        # generative_le.py の query_prompt
    ├── geo_methods/*.txt        # 9 手法
    └── geval/*.txt              # 7 観点（上流とバイト一致）
```

`UPSTREAM.md` に記録する値（Phase 0 で実測済み）:

| 上流パス | SHA-256 |
|---|---|
| `LICENSE` | `1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6` |
| `src/utils.py` | `569baf8060d5a4a343da09f367cc6c9a746db19b0a700a0f70b42f0aea42bcea` |
| `src/geo_functions.py` | `215917e99aa5c30669168130e67a8cfc4bc2200708a04b3cf5d6247d39a83811` |
| `src/generative_le.py` | `1a2a1c6654934e8d4fe64da016f753f506533d483831396df89bc042b230a601` |
| `src/run_geo.py` | `00af7393ee0b548c5b52895a2399aa71c99bdd0e4c91eb19a846817f6c47ca09` |
| `src/search_try.py` | `d3c6871dbeb9a94ed408ef2c5c24ae34284b9e462bbde5b1be3f7b34ea436a03` |
| `geval_prompts/*.txt`（7 件） | `docs/upstream-audit.md` §18.1 に全件記載 |

---

## 5. 結果（Consequences）

### 5.1 良い面

- **再現性**: vendored ファイルの SHA-256 をテストで検証するため、上流の改変が混入したら CI で落ちる。
- **比較可能性**: 上流指標と修正指標を同じ入力で並べて固定できる（§8.2 の要求）。
- **依存の健全化**: 使わない依存（`trafilatura`, `readabilipy`, `beautifulsoup4`, `gradio`, `pandas`, `tqdm`）を持ち込まない。
- **プロバイダー非依存**: LLM 呼び出しはすべて `LLMClient` 経由になり、上流のハードコードモデルが残らない。
- **データセットの隔離**: CC BY-SA 4.0 のデータをリポジトリに入れない設計にできる（§6）。

### 5.2 悪い面・注意点

- 上流の更新に自動追従できない（vendored のため）。手動で差分確認が必要。ただし F9 より、上流の更新は期待薄。
- `metrics_objective.py` は「関数本体は無改変、import 行のみ削減」という中間状態になる。差分を `UPSTREAM.md` に明記し、テストで関数本体の一致を検証する。
- 上流の指標が壊れているため、「上流の数値を再現する」ことは目標にしない。**上流実装の出力は「参照値」として記録するだけ**にとどめる。
- 手法プロンプトは抽出作業が発生する。抽出ミスを防ぐため、上流ファイルの部分文字列であることをテストで検証する。

---

## 6. ライセンス遵守の設計

| 義務 | 対応 |
|---|---|
| Apache-2.0: ライセンス全文の同梱 | `third_party/geo_optim/LICENSE`（バイト一致） |
| Apache-2.0: 帰属表示 | `THIRD_PARTY_NOTICES.md` にリポジトリ URL、コミット SHA、著者（git 履歴上の Pranjal Aggarwal / Vishvak Murahari）、ライセンス名を記載 |
| Apache-2.0: 変更の明示 | `UPSTREAM.md` に「無改変 / import 行のみ削減 / 抽出」をファイルごとに明記 |
| Apache-2.0: 特許条項 | ソースのまま利用するため追加対応不要 |
| CC BY-SA 4.0: 表示 | データセットを配布しない場合は発生しない。README に出典として記載 |
| CC BY-SA 4.0: 継承 | **データセットの内容をリポジトリにコミットしない**。テストフィクスチャは自作の合成データのみ |

> 注意: 上流 `LICENSE` の著作権者名は未記入のテンプレート（`Copyright [yyyy] [name of copyright owner]`）。帰属は git 履歴と BibTeX を根拠に「著者: Pranjal Aggarwal ほか」と記載する。

---

## 7. 見直し条件（この決定を撤回すべき場合）

- 上流が `pyproject.toml` と `__init__.py` を整備し、パッケージとして `pip install` できるようになった場合 → Submodule を再検討。
- 上流が固定プール評価に対応し、Issue #4 を修正した場合 → Adapter の一部を上流実装に戻す。
- 上流がメジャーアップデートして手法プロンプトを変更した場合 → vendored の再取得と差分確認。
- ExtendedGEOBench が公開された場合 → データセット層の設計を見直す。

---

## 8. 関連ドキュメント

- `documents/plan.md` §3（基本方針）, §5（統合方式）, §6（Phase 2）, §13（実行指示）
- `docs/upstream-audit.md`（Phase 0 調査）
- `docs/implementation-plan.md`（実装計画）
- `docs/upstream-integration.md`（Phase 2 で作成。機能別の再利用/改修/再実装/除外の判定）
