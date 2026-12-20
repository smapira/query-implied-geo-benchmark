# 上流調査レポート: GEO-optim/GEO（Phase 0）

| 項目 | 値 |
|---|---|
| 調査日 | 2026-12-20 (JST) |
| 調査対象リポジトリ | https://github.com/GEO-optim/GEO |
| 上流コミット（ピン留め候補） | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` |
| ソースコードの最終変更コミット | `7102d71ba92ec5e443e8ce76237840e381dda910`（2025-01-19） |
| 対象データセット | https://huggingface.co/datasets/GEO-Optim/geo-bench（revision `d60a5051227ab4b7e8f63429a3d25a574a827f9f`） |
| 対象論文 | arXiv:2311.09735v3（KDD 2024） |
| 関連計画 | `documents/plan.md` §4 |

本書は `documents/plan.md` §4.1 / §4.2 の調査結果を記録する。記述は次の3種に分類する。

- **【事実】** ソースコード・実データ・一次情報を直接確認したもの
- **【推測】** 事実から導いた推論。検証していない
- **【不明】** 確認できていない、または上流に情報が存在しないもの

---

## 0. 調査方法と再現手順

調査は実コードを読んで行った。README の記述のみで判断した項目はない。

```sh
# 1) 上流リポジトリをリポジトリ外にクローン（作業ツリーを汚さない）
git clone https://github.com/GEO-optim/GEO.git ~/.cache/qigeo-upstream/geo
cd ~/.cache/qigeo-upstream/geo
git rev-parse HEAD        # c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888
git log --format='%h %ad %s' --date=short
git log -1 --format='%h %ad %s' --date=iso -- src requirements.txt geval_prompts

# 2) データセットを revision 固定で取得（HF API + resolve URL）
curl -sL https://huggingface.co/api/datasets/GEO-Optim/geo-bench
curl -sL -o test.jsonl https://huggingface.co/datasets/GEO-Optim/geo-bench/resolve/d60a5051227ab4b7e8f63429a3d25a574a827f9f/test.jsonl

# 3) 論文は arXiv HTML 版（v3）を取得
curl -sL https://arxiv.org/html/2311.09735v3

# 4) Issue / PR は gh api（読み取りのみ。Issue 作成・PR 作成・push は行っていない）
gh api repos/GEO-optim/GEO
gh api 'repos/GEO-optim/GEO/issues?state=all'
```

クローン先とダウンロード先はリポジトリ外（`~/.cache/qigeo-upstream/`）。本リポジトリ内に未追跡の巨大ディレクトリは作成していない。

検証用の一時実行は `uv run --with nltk` で行い、`nltk` の `punkt` / `punkt_tab` を取得して上流の評価関数を実際に動かした（§7 の実測値はこの実行結果）。

---

## 1. リポジトリ基本情報【事実】

| 項目 | 値 |
|---|---|
| default branch | `main` のみ（他ブランチなし） |
| タグ | 0 件 |
| コミット数 | 27 |
| 初回コミット | `1875b7f` 2023-10-29 "Initial commit" |
| HEAD | `c9e985f` 2025-10-29 "web"（変更は `docs/GEO/index.html` のみ） |
| ソース最終更新 | `7102d71` 2025-01-19 "Fix Bugs and Add prompts" |
| コントリビュータ | Pranjal2041 (20), vmurahari3 (7) |
| Stars / Forks | 363 / 67（2026-12-20 時点） |
| Open issues | 3（#4, #5, #6） |
| PR | 1 件（#3 "save"、closed） |
| ライセンス | Apache License 2.0（`LICENSE` 201 行） |
| パッケージング | なし（`pyproject.toml` / `setup.py` / `setup.cfg` なし） |
| CI | なし |
| テスト | なし |

### 1.1 コミット履歴の性格

`src/` を含むコミットは 2 件だけである。

| コミット | 日付 | 内容 |
|---|---|---|
| `4b78a82` | 2023-11-26 | "Update Readme" — `src/` を初めて追加 |
| `7102d71` | 2025-01-19 | "Fix Bugs and Add prompts" — `geval_prompts/` 7 ファイル追加、`requirements.txt` の `openai` を `openai<1.0.0` に変更、`run_geo.py` の import を `from src.geo_functions import *` → `from geo_functions import *`、`load_dataset("GEO-Optim/geo-bench")` → `load_dataset(..., 'test')` |

【推測】実質的にメンテナンスされているのは 2023-11 と 2025-01 の 2 時点のみで、以降は Issue への応答もない（#4 は 2025-07 起票、#5 は 2025-09 起票で、いずれも未返答）。上流の追加修正は期待できないと考えるのが妥当。

---

## 2. ディレクトリ構成【事実】

```text
GEO-optim/GEO/
├── .gitignore                    # GitHub 標準 Python テンプレート
├── LICENSE                       # Apache-2.0 全文（201 行）
├── README.md                     # 72 行。インストール・実行・カスタム GEO 追加方法
├── requirements.txt              # 6 行（バージョン未固定）
├── docs/                         # GitHub Pages 用の紹介サイト（4.0MB）
│   ├── index.html
│   └── GEO/
│       ├── README.md             # 「Nerfies」テンプレート由来。CC BY-SA 4.0 の表示あり
│       ├── index.html
│       └── static/{css,js,images,videos}
├── geval_prompts/                # G-Eval 主観評価プロンプト 7 ファイル（各 23〜32 行）
│   ├── diversity_detailed.txt
│   ├── follow_detailed.txt
│   ├── influence_detailed.txt
│   ├── relevance_detailed.txt
│   ├── subjcount_detailed.txt
│   ├── subjpos_detailed.txt
│   └── uniqueness_detailed.txt
├── GEO-Bench/
│   ├── .gitignore
│   └── leaderboard/              # Hugging Face Spaces 用 Gradio アプリ
│       ├── app.py                # 254 行。gradio + pandas
│       ├── constants.py          # 31 行。メトリクス名とタグ定義
│       ├── leaderboard.jsonl     # 10,000 行。メソッド別の評価結果
│       └── README.md             # Space 設定（sdk: gradio, license: apache-2.0）
└── src/                          # 実行コード本体（5 ファイル・合計 864 行）
    ├── generative_le.py          #  45 行
    ├── geo_functions.py          # 265 行
    ├── run_geo.py                # 108 行
    ├── search_try.py             # 163 行
    ├── utils.py                  # 283 行
    └── global_cache.json         #   8 行（サンプルキャッシュ 1 件）
```

---

## 3. エントリーポイント【事実】

- 唯一のエントリーポイントは `src/run_geo.py`。README は `cd src && python run_geo.py` を指示する。
- `src/` は Python パッケージではない（`__init__.py` なし）。`run_geo.py` は `from utils import ...` / `from geo_functions import *` というフラット import を使うため、**カレントディレクトリが `src/` でないと import に失敗する**。
- `__main__` ブロック:

```python
dataset = load_dataset("GEO-Optim/geo-bench", 'test')
for i, k in enumerate(dataset['test']):
    print(improve(k['query'], idx=int(k['sugg_idx']), impression_fn=impression_wordpos_count_simple))
```

- `improve(query, idx, sources=None, summaries=None, impression_fn=..., returnFullData=False, static_cache=...)` が実質的な実行単位。`idx` は「ブースト対象の文書インデックス」。
- その他の `__main__`: `search_try.py`（検索ハンドラの単体実行）。`generative_le.py` / `geo_functions.py` / `utils.py` には `__main__` なし。

---

## 4. モジュール間の依存関係【事実】

```text
run_geo.py
 ├─ utils.py        (get_answer, extract_citations_new, impression_*)
 ├─ geo_functions.py (import *  → 9 個の最適化関数)
 ├─ datasets.load_dataset
 └─ numpy

utils.py
 ├─ search_try.py     (search_handler)          ← モジュール末尾 221 行目で import
 ├─ generative_le.py  (generate_answer)         ← モジュール末尾 222 行目で import
 ├─ nltk (sent_tokenize / word_tokenize)
 ├─ openai (Completion.create) — 到達不能コード内
 └─ json, math, itertools, glob, os, re, time

search_try.py
 ├─ requests, bs4.BeautifulSoup, readabilipy, trafilatura, nltk
 └─ openai (ChatCompletion.create)

generative_le.py
 └─ openai (ChatCompletion.create)

geo_functions.py
 ├─ openai (ChatCompletion.create)
 └─ json, os, pickle, uuid
```

特徴（いずれも【事実】）:

- 循環 import はない。ただし `utils.py` が **関数定義より後ろ（217〜222 行目）で** `import os` / `from search_try import ...` / `from generative_le import ...` を実行しており、import 順序が暗黙的で読みにくい。
- `search_try.py` と `generative_le.py` は **import 時に `os.environ["OPENAI_API_KEY"]` を評価**する（12 行目 / 15 行目）。したがって `utils.py` を import するだけで API キーが必須になる。
- `run_geo.py` は `from geo_functions import *` を使っており、名前空間が汚染される。
- `geo_functions.py` は `set_trace`（pdb）を残している（146 行目）。

---

## 5. 依存ライブラリとバージョン【事実】

### 5.1 `requirements.txt`（全文）

```text
tqdm
openai<1.0.0
beautifulsoup4
readabilipy
trafilatura
datasets
```

- バージョン制約は `openai<1.0.0` のみ。他は無制約で、`uv.lock` / `requirements.lock` も存在しない。
- README の推奨環境は `conda create -n geo python=3.9`。

### 5.2 `requirements.txt` に無いが import されている依存【事実】

| ライブラリ | 使用箇所 | 備考 |
|---|---|---|
| `nltk` | `utils.py`（sent_tokenize / word_tokenize）、`search_try.py` | `punkt` / `punkt_tab` のデータが別途必要。未取得だと `LookupError` |
| `numpy` | `run_geo.py` | |
| `requests` | `search_try.py` | 他パッケージの推移的依存で入る可能性はあるが明示されていない |
| `gradio`, `pandas` | `GEO-Bench/leaderboard/app.py` | リーダーボード用。本体実行には不要 |

【推測】クリーンな Python 3.9 環境で `pip install -r requirements.txt` しただけでは `import nltk` で落ちる可能性が高い。

### 5.3 依存ライブラリのライセンス【事実】（PyPI メタデータを 2026-12-20 に確認）

| パッケージ | PyPI 最新版 | ライセンス | 商用利用 |
|---|---|---|---|
| openai | 3.74.1（上流は `<1.0.0` を指定） | Apache-2.0 | 可 |
| datasets | 5.2.0 | Apache-2.0 | 可 |
| trafilatura | 2.4.0 | Apache-2.0 | 可 |
| readabilipy | 0.3.0 | MIT | 可 |
| beautifulsoup4 | 4.15.0 | MIT | 可 |
| nltk | 3.10.4 | Apache-2.0 | 可 |
| numpy | 2.5.5 | BSD-3-Clause ほか | 可 |
| tqdm | 4.70.2 | MPL-2.0 AND MIT | 可（MPL はファイル単位の弱いコピーレフト） |
| gradio | 6.34.0 | Apache-2.0 | 可（採用しない） |
| pandas | 3.1.2 | BSD-3-Clause | 可（採用しない） |
| requests | 2.34.2 | Apache-2.0 | 可 |

非商用・研究限定のライセンスは **1 件も存在しない**。

---

## 6. データの入力・出力形式【事実】

### 6.1 入力: GEO-Bench（Hugging Face）

| 項目 | 値 |
|---|---|
| データセット ID | `GEO-Optim/geo-bench` |
| revision | `d60a5051227ab4b7e8f63429a3d25a574a827f9f`（lastModified 2025-01-19） |
| ライセンス | `cc-by-sa-4.0` |
| リポジトリサイズ | 176 MB |
| config / split | `train`（train, val）、`test`（test） |

| ファイル | サイズ | 行数 | フィールド |
|---|---|---|---|
| `test.jsonl` | 87.6 MB | 1000 | `query`, `tags`, `sources`, `sugg_idx` |
| `train.jsonl` | 786 KB | 8000 | `query`, `dset`, `sugg_idx`（**`sources` なし**） |
| `val.jsonl` | 95.9 KB | 1000 | `query`, `dset`, `sugg_idx`（**`sources` なし**） |
| `GEO-bench.jsonl` | 87.5 MB | 1000 | `query`, `tags`, `sources`（**`sugg_idx` なし**） |

`test.jsonl` の実測統計:

- `sources` は `{raw_text, url, cleaned_text}` の配列。件数は 5 件が 997 行、4 件が 2 行（行 984, 989）、3 件が 1 行（行 988）。
- `sugg_idx` の分布は 0:197 / 1:189 / 2:200 / 3:215 / 4:199。**`sugg_idx >= len(sources)` となる行は 0 件**（範囲外参照は発生しない）。
- `cleaned_text` が空の文書が 1 件（行 949 の source 0）。
- `query` の重複が 11 種（各 2 回、余剰行 11 行）。
- `cleaned_text` の合計 23.0 M 文字（中央値 4,804 文字、最大 24,693 文字）、`raw_text` の合計 62.1 M 文字。
- `tags` は 2〜10 要素（8 要素が 270 行）。
- 取得元ドメイン上位: wikipedia.org 7.7%、reddit.com 5.3%、nih.gov 1.7%、britannica.com 1.2%、webmd.com 0.8%（全 4,996 文書）。

### 6.2 出力

- 上流コードの出力は `print()` のみ。`improve()` は `(improvements: np.ndarray[手法数, 文書数], improved_mask)` を返すが、**構造化された実験ログ・結果ファイルは一切書かない**。
- 永続化されるのは JSON キャッシュ 3 種（§9）と、`response_usages*/` 配下の pickle（後述のとおり未作成ディレクトリで失敗する）。

### 6.3 【重要】上流コードはデータセットの `sources` を使っていない

- `run_geo.py` の `__main__` は `improve(k['query'], idx=int(k['sugg_idx']), ...)` と呼び、`sources` / `summaries` を渡さない。
- `utils.get_answer(query, summaries=None, ...)` は、キャッシュに無いクエリに対して `search_try.search_handler(query, source_count=n)` を呼び、**Google 検索をその場で実行して**文書を取得する。
- ソースツリー全体を grep しても `cleaned_text` / `raw_text` は一度も参照されない（`git log -S'cleaned_text'` も 0 件）。
- この食い違いは上流 Issue #4（"about benchmark test pipeline"、2025-07-18 起票、**未解決**）で第三者が指摘している。

【推測】上流のコードは「論文の固定プール評価」ではなく「ライブ検索での実運用評価」を行う実装であり、論文の再現には使えない。

---

## 7. 評価指標の実装【事実】

すべて `src/utils.py` にある。

### 7.1 前処理

| 関数 | 行 | 内容 |
|---|---|---|
| `extract_citations_new(text)` | 27–40 | 段落分割（`\n\n`）→ `nltk.sent_tokenize` → `nltk.word_tokenize`。各文を `(tokens, sentence, [citation_numbers])` のタプルにする。引用は正規表現 `r'\[[^\w\s]*\d+[^\w\s]*\]'` で検出し、最初の整数を取る |
| `get_num_words(line)` | 24–25 | `len([x for x in line if len(x) > 2])` — **3 文字未満のトークンを語数に数えない** |

### 7.2 客観指標（論文式との比較）

論文（arXiv:2311.09735v3, 式(2)(3)）の定義:

```
Imp_wc (c_i, r) = Σ_{s ∈ S_ci} |s|                          / Σ_{s ∈ S_r} |s|
Imp_pwc(c_i, r) = Σ_{s ∈ S_ci} |s| · e^{-pos(s)/|S|}        / Σ_{s ∈ S_r} |s|
```

| 上流関数 | 行 | 論文の式 | 主な差異 |
|---|---|---|---|
| `impression_word_count_simple` | 55–64 | Imp_wc | ① 正規化が「応答全体の語数」ではなく「5 文書のスコア合計」で割っている（＝相対シェアになる）② 語数が `get_num_words`（3 文字以上のみ）③ 引用が 1 件も無いと一様分布 `[1/n]*n` を返す |
| `impression_pos_count_simple` | 67–77 | Imp_pwc の語数項を 1 に置換 | 指数の分母が `len(sentences)-1` で、論文の `|S|` と 1 ずれる |
| `impression_wordpos_count_simple` | 42–53 | Imp_pwc | ①②③ に加え、指数の分母が `len(sentences)-1` |
| `impression_para_based` | 80–115 | **論文に記述なし**（論文 HTML 内に "paragraph" は 0 回） | 段落単位の独自指標。α=1.1, β=1.5, γ₂=1/e のハードコード。`run_geo.py` の `IMPRESSION_FNS` にも未登録 |

上流の共通バグ:

- `scores[cit-1] += score` を `try/except` で囲んでいるため、**引用番号 `0` は `scores[-1]`（末尾＝5 番目の文書）に加算される**。`cit > n` は `IndexError` を捕まえて `Citation Hallucinated` と表示するだけ。
- `normalize=True` かつ `sum(scores)==0` のとき `[1/n]*n` を返すため、**引用が 1 件も無い応答が「全 5 文書が均等に引用された」扱いになる**。

### 7.3 実測による検証

上流関数を `nltk` 同梱のまま実行して確認した（`uv run --with nltk`）。

入力（フィクスチャ）:

```
Alpha beta gamma delta[1]. Epsilon zeta eta theta[2][3]. Iota kappa lambda[1].

Mu nu xi omicron[1, 2, 3].
```

| 指標 | 結果 |
|---|---|
| 上流 `impression_wordpos_count_simple` | `[0.6590534330210551, 0.1704732834894724, 0.1704732834894724, 0.0, 0.0]` |
| 論文式 Imp_pwc（`|S|=4`, `Σ|s|=38`） | `[0.322256, 0.112721, 0.112721, 0.0, 0.0]` |
| 論文式 Imp_wc | `[0.394737, 0.144737, 0.144737, 0.0, 0.0]` |

| エッジケース | 上流の挙動（実測） |
|---|---|
| 引用なしの応答 | `[0.2, 0.2, 0.2, 0.2, 0.2]`（一様分布） |
| 引用 `[0]` のみ | `[0.0, 0.0, 0.0, 0.0, 1.0]`（末尾の文書に加算） |
| 引用 `[7]` のみ（n=5） | `Citation Hallucinated: 7` を表示し、結果は一様分布 |
| `[1, 2, 3]` 形式 | **引用として認識されない**（正規表現が `]` 直後以外を許さない） |
| `get_num_words("a an the i am")` | `1`（"the" のみ） |

### 7.4 主観指標（G-Eval）

- `impression_subjective_impression(sentences, query, n=5, normalize=True, idx=0, metric=...)`（140–215 行）が本体。
- `impression_subjpos_detailed` / `diversity` / `uniqueness` / `follow` / `influence` / `relevance` / `subjcount` の 7 関数は、いずれも `metric=` を差し替えてこの関数に委譲するだけ。
- 実装は `geval_prompts/*.txt` の `[1]` を `[{idx+1}]` に置換し、`{query}` と `{answer}` を埋めて `gpt-3.5-turbo-instruct` に `logprobs=5, max_tokens=3` で投げ、上位 logprob の確率加重平均で 1〜5 点を得る方式（G-Eval の logprob 版）。
- **しかし 176 行目に無条件 `return` があり、177 行目以降の G-Eval 呼び出しは到達不能（デッドコード）である。** 実際の戻り値は「キャッシュにヒットすればその値、しなければ `[0, 0, ...]`」。
- キャッシュは `gpt-eval-scores-cache_new-new.json` 固定パスだが、**このファイルはリポジトリに存在しない**。
- `run_geo.py` は主観指標のとき全ゼロ行を除外する（`~np.all(scores == 0, axis=1)`）ため、キャッシュが無い環境では空配列の平均（`nan`）になる。

【推測】主観指標は現状の上流コードでは事実上利用できない。

---

## 8. LLM API の呼び出し箇所【事実】

| # | ファイル:行 | 関数 | モデル | パラメータ | 用途 |
|---|---|---|---|---|---|
| 1 | `search_try.py:18` | `clean_source_gpt35` | `gpt-3.5-turbo` | temperature=0, max_tokens=1800, top_p=1 | 取得した Web 本文の整形 |
| 2 | `generative_le.py:27` | `generate_answer` | `gpt-3.5-turbo-16k` | temperature=0.5, max_tokens=1024, n=num_completions | 回答生成 |
| 3 | `geo_functions.py:39` | `call_gpt` | `gpt-3.5-turbo-16k`（既定） | temperature=0.0, max_tokens=3192, n=num_completions | 9 個の GEO 手法 |
| 4 | `utils.py:187` | `impression_subjective_impression` | `gpt-3.5-turbo-instruct` | temperature=0, max_tokens=3, logprobs=5 | 主観評価（**到達不能**） |

すべて **`openai<1.0.0` の旧 API**（`openai.ChatCompletion.create` / `openai.Completion.create`）を使う。`openai.api_key = os.environ["OPENAI_API_KEY"]` は import 時に評価される（`search_try.py:12`, `generative_le.py:15`）。`generative_le.py:19` は `openai.api_base` を毎回 `https://api.openai.com/v1` に上書きする。

モデル名はすべてハードコード。プロバイダー差し替えの口はない。

---

## 9. キャッシュ機構【事実】

| 対象 | 実装 | ファイル | 環境変数 |
|---|---|---|---|
| 検索結果＋回答 | `utils.get_answer` | `global_cache.json` | `GLOBAL_CACHE_FILE`、`STATIC_CACHE` |
| GEO 最適化の LLM 出力 | `geo_functions.call_gpt` | `geo_optimizations_cache_{model}.json` | `GEO_CACHE_FILE`、`STATIC_CACHE` |
| 主観評価スコア | `utils.impression_subjective_impression` | `gpt-eval-scores-cache_new-new.json` | `SUBJ_STATIC_CACHE` |

- キーは `str((user_prompt, system_prompt))` という **タプルを文字列化したもの**。プロンプト全文がキーになるため巨大、かつ Python の `repr` に依存する。
- `geo_optimizations_cache_*.json` と `gpt-eval-scores-cache_new-new.json` は**リポジトリに含まれていない**。`call_gpt` は `json.load(open(cache_file, 'r'))` を無条件に実行するため、初回呼び出しで `FileNotFoundError` になる（上流の `src/` にあるのは `global_cache.json` のみ）。
- `get_answer` は `check_summaries_exist` で「summary のリストが完全一致するか」を線形探索する。
- キャッシュ書き込みは `json.dump(cache, open(CACHE_FILE, 'w'))` で、**アトミックでない**（途中終了でファイル破損）。
- `STATIC_CACHE` は環境変数の値が `'True'` のときだけ有効（`os.environ.get('STATIC_CACHE', None)=='True'`）。

---

## 10. 独自 GEO アルゴリズムの登録方法【事実】

1. `src/geo_functions.py` に `def my_method(summary: str) -> str:` を定義する。
2. `src/run_geo.py` の `GEO_METHODS` 辞書に `'my_method': my_method` を追加する。
3. `run_geo.py` の `improve()` が `GEO_METHODS` を全件ループし、`summaries[idx]` だけを差し替えて回答を再生成する。

`GEO_METHODS` の現状の登録内容（10 件）:

| キー | 関数 | 論文の手法名 |
|---|---|---|
| `identity` | `identity`（`run_geo.py:11`） | ベースライン |
| `fluent_gpt` | `fluent_optimization_gpt` | Fluency Optimization |
| `unique_words_gpt` | `unique_words_optimization_gpt` | Unique Words |
| `authoritative_mine` | `authoritative_optimization_mine` | Authoritative |
| `more_quotes_mine` | `more_quotes_mine` | Quotation Addition |
| `citing_credible_mine` | `citing_credible_sources_mine` | Cite Sources |
| `simple_language_mine` | `simple_language_mine` | Easy-to-Understand |
| `technical_terms_mine` | `technical_terms_mine` | Technical Terms |
| `stats_optimization_gpt` | `stats_optimization_mine` | Statistics Addition |
| `seo_optimize_mine2` | `seo_optimize_mine2` | Keyword Stuffing |

- 関数のシグネチャは `f(summary: str) -> str` 固定。メタデータ（手法名・論文での対応・プロンプト）を持たない。
- `run_geo.py` には `IMPRESSION_FNS`（指標名 → 関数の 11 エントリ辞書）もあるが、`__main__` からは使われていない。
- キー名と関数名が食い違う（`stats_optimization_gpt` → `stats_optimization_mine`）。

---

## 11. テストコードの有無【事実】

- テストコードは**一切存在しない**（`test*`, `conftest*`, `pytest.ini`, `tox.ini`, `Makefile`, `.github/workflows` を検索して 0 件）。
- CI / lint / format 設定も無い。
- `.gitignore` は GitHub 標準の Python テンプレートに `scratch/` を追記したもの。

---

## 12. 既知の不具合および技術的負債【事実】

### 12.1 実行を止める不具合

| # | 内容 | 根拠 |
|---|---|---|
| B1 | キャッシュファイルが無いと `FileNotFoundError` | `geo_functions.py:23` が `json.load(open(cache_file,'r'))` を無条件実行。該当ファイルはリポジトリに無い |
| B2 | `response_usages/` と `response_usages_16k/` ディレクトリが無く `pickle.dump` が失敗 | `search_try.py:38`, `generative_le.py:44`, `geo_functions.py:71`。`.gitignore` にも無い |
| B3 | Google 検索の結果が空になり `IndexError` | 上流 Issue #5（未解決）。`search_try.py:75` の `requests.get("https://www.google.com/search?q=...")` がブロックされ `sources` が空になる |
| B4 | `OPENAI_API_KEY` 未設定で import 時に `KeyError` | `search_try.py:12`, `generative_le.py:15` |
| B5 | `nltk` が `requirements.txt` に無い | §5.2 |

### 12.2 評価の正しさに関わる不具合

| # | 内容 | 根拠 |
|---|---|---|
| B6 | 主観指標がデッドコード | `utils.py:176` の無条件 `return` |
| B7 | 引用 `[0]` が 5 番目の文書に加算される | `utils.py:51,62,75` の `scores[cit-1]` と `try/except` |
| B8 | 引用なし応答が一様分布になる | `utils.py:53,64,77` |
| B9 | `[1, 2, 3]` 形式の引用が認識されない | `utils.py:29` の正規表現 |
| B10 | 指数の分母が `|S|-1` | `utils.py:48,73` |
| B11 | 正規化の基準が論文と異なる | §7.2 |
| B12 | 語数カウントが 3 文字未満を除外 | `utils.py:25` |

### 12.3 設計上の負債

- 旧 OpenAI SDK（`openai<1.0.0`）前提。現行 SDK は 3.x で、移行が必要。
- モデル名・パス・ディレクトリ名がハードコード。`temperature=0.5` も固定（論文は 0.7）。
- `call_gpt` のリトライは `for attempt in range(10)` で、全滅時に `responses` が未定義のまま参照される（`UnboundLocalError`）。
- `call_gpt` 内 `messages[0]['content'][:-200]` は代入が無く**無意味な文**（65–66 行）。
- 例外を広く `except Exception` で握りつぶし `print` するだけ。
- `from geo_functions import *`、`from pdb import set_trace as bp` が残存。
- 相対パス前提で、`cwd` が `src/` でないと動かない。
- 結果の永続化が無く、実験の再現に必要な条件（モデル・温度・プロンプト・日時）を記録しない。
- `tqdm` を `requirements.txt` に入れているが、コード内で使っていない。

### 12.4 上流 Issue の状況【事実】

| # | 状態 | タイトル | 要旨 |
|---|---|---|---|
| #1 | closed | Downloaded dataset can not be applied | `sugg_idx` が train に無い。`7102d71` で config `'test'` を指定する修正 |
| #2 | closed | Unable to find the g-eval prompts | `geval_prompts/` が欠けていた。`7102d71` で追加 |
| #3 | closed (PR) | save | マージされたかは未確認 |
| #4 | **open** | about benchmark test pipeline | 固定プール（test.jsonl の sources）を使わずライブ検索しているのは意図的か |
| #5 | **open** | Run ./run_geo.py occur error from the ./search_try.py is null | 検索結果が空で `IndexError` |
| #6 | **open** | GEO_optim | 本文なし |

---

## 13. 論文（arXiv:2311.09735v3）との対応【事実】

| 項目 | 論文 | 上流実装 |
|---|---|---|
| バージョン | v3（2024-06-28）、KDD '24、DOI 10.1145/3637528.3671900、CC BY 4.0 | — |
| 文書取得 | Google 上位 5 件 | ライブ検索（`search_try.search_handler`、`source_count=5`） |
| 文書の扱い | 「要約は行わず全文を与える」 | `clean_source_gpt35` で GPT-3.5 に整形させ、`summarize_text_identity` で **8,000 文字に切り詰め** |
| 回答生成モデル | gpt-3.5-turbo | `gpt-3.5-turbo-16k` |
| 温度 | 0.7 | 0.5 |
| サンプル数 | 5 応答 | `num_completions=5`（`run_geo.py:63,85`） |
| 指標 | Imp_wc, Imp_pwc, Subjective Impression（7 観点） | §7 のとおり。主観は到達不能 |
| 手法 | 9 手法 + ベースライン | 10 エントリ（§10） |
| Table 1 のベースライン PAWC | 19.5 | 上流実装の出力と直接比較できるかは【不明】（スケールが異なる） |
| `pos(s)` の定義 | 論文に定義なし（0 始まりか 1 始まりか不明） | 0 始まり（`enumerate`） |
| `|s|`（語数）の定義 | 「文の語数」とのみ記載 | 3 文字以上のトークン数 |

---

## 14. ライセンス調査（§4.2）【事実】

### 14.1 ソースコード

- **Apache License 2.0**。商用利用・改変・再配布・特許使用が可能。条件は著作権表示とライセンス全文の同梱、変更点の明示。
- `NOTICE` ファイルは存在しない。
- `LICENSE` 末尾の著作権者行は `Copyright [yyyy] [name of copyright owner]` の**テンプレートのまま未記入**（189 行目）。著作権者名はリポジトリ上に明示されていない。
- 帰属表示は git 履歴と README の Citation ブロック（BibTeX）に依存している。

### 14.2 データセット

- **CC BY-SA 4.0**（HF のデータセットカードに `license: cc-by-sa-4.0`）。
- 商用利用は可能。ただし **表示（Attribution）** と **継承（ShareAlike）** の義務がある。
- **ShareAlike の影響**: データセットの全部または実質的部分を改変して配布する場合、その派生物も CC BY-SA 4.0 で提供しなければならない。リポジトリにデータセットの一部をコミットすると、そのファイルについて CC BY-SA 4.0 が適用される。
- **収録コンテンツの権利**: `sources` の `raw_text` / `cleaned_text` は実在の Web ページから取得した第三者コンテンツ（wikipedia.org 7.7%、reddit.com 5.3% ほか）。データセットカードは全体に CC BY-SA 4.0 を付与しているが、**原著作権者との個別の許諾関係はデータセット上に記載がない【不明】**。
- クエリの由来は MS MARCO / ORCAS-1 / Natural Questions / AllSouls / LIMA / Davinci-Debate / Perplexity Discover / ELI5 / GPT-4 生成（データセットカードの記載）。

### 14.3 依存モデル

- コードはモデルの重みを同梱していない。モデルはすべて OpenAI API 経由で呼ぶ。
- したがって「依存モデルのライセンス」は発生しない。ただし OpenAI API の利用規約（出力の利用条件）には従う。
- 学習済み重みを取得して同梱する計画はない。

### 14.4 論文・ウェブサイト

- 論文（arXiv v3）は CC BY 4.0。図表の転載は出典明記で可能。
- `docs/` の紹介サイトは **Nerfies テンプレート**由来で、`docs/GEO/README.md` に CC BY-SA 4.0 の表示がある。本プロジェクトでは採用しない。

### 14.5 商用利用を制限する依存の有無

| 対象 | ライセンス | 商用利用を制限するか |
|---|---|---|
| 上流ソースコード | Apache-2.0 | しない |
| 依存 Python ライブラリ（11 件） | Apache-2.0 / MIT / BSD / MPL-2.0 | しない |
| GEO-Bench | CC BY-SA 4.0 | **制限しないが ShareAlike と表示義務がある** |
| 論文 | CC BY 4.0 | しない |
| モデル重み | 同梱なし | 該当なし |

**結論: 商用利用を禁止・制限する依存関係は存在しない。** ただしデータセットの CC BY-SA 4.0 は「無条件に導入してはならない」条件（ShareAlike）を持つため、**リポジトリへのコミット方針を決める必要がある**（§16 U3）。

---

## 15. ExtendedGEOBench の利用可能性【事実】

`README.md` §4.1 が調査を求めている ExtendedGEOBench について:

- Hugging Face の `GEO-Optim` 組織のデータセットは `geo-bench` の 1 件のみ（`/api/datasets?author=GEO-Optim`）。Spaces は 0 件。
- HF 全体を `ExtendedGEOBench` で検索 → 0 件。`extended geo` で 1 件（`anon-bmvc/extended-geo-qa`、無関係）。
- GitHub を `ExtendedGEOBench` で検索 → 0 リポジトリ。
- 名称の初出は QI-GEO 論文（arXiv:2609.27845v1、2026-08-19）。同論文は RAID（arXiv:2508.11158）が「ExtendedGEOBench で GEO-Bench を拡張した」と記述している。
- ただし RAID 論文 v3 の本文に `ExtendedGEOBench` という語は **0 回**で、代わりに「topic-related query variants で GEO-BENCH を拡張した」と記述がある。公開データセットへのリンク・コードリポジトリの記載も無い。

**結論: ExtendedGEOBench は公開されていない（2026-12-20 時点で確認できず）。**【不明】著者への問い合わせなしに入手可否は判断できない。

---

## 16. 不明な点

| ID | 不明な点 | 状態 |
|---|---|---|
| A1 | ExtendedGEOBench の入手可否 | 公開リポジトリ・HF に存在せず |
| A2 | 論文の `pos(s)` が 0 始まりか 1 始まりか | 論文に定義なし |
| A3 | データセットの第三者コンテンツの原著作権者との関係 | データセットカードに記載なし |
| A4 | 論文 Table 1 の数値（PAWC 19.5 等）のスケール | 上流実装は 0〜1 の相対値。スケールの対応が不明 |
| A5 | `impression_para_based` の由来と係数 | 論文に記載なし |
| A6 | 上流 `LICENSE` の著作権者名（未記入） | リポジトリ上に明示なし。BibTeX の著者名が唯一の手がかり |
| A7 | PR #3 がマージされたか | 未確認 |
| A8 | 主観指標の G-Eval が当時の OpenAI モデルでどの程度再現できるか | 到達不能コードのため実測不能 |

> 注: 実装計画書（`docs/implementation-plan.md` §10）の未確定事項は別の番号体系（U1〜U10）を使っている。本書の A1〜A8 は調査で見つかった事実ベースの不明点である。

---

## 17. 調査結果のまとめ

1. 上流は **864 行・5 ファイルの小規模な研究コード**。テスト・CI・パッケージングは無い。
2. **再利用価値が高いのは 3 つ**: 9 個の GEO 手法プロンプト（`geo_functions.py`）、客観指標の実装（`utils.py`）、G-Eval プロンプト（`geval_prompts/`）。
3. **再利用できないのは 2 つ**: 検索パイプライン（`search_try.py` — Google スクレイピング、Issue #5 で破綻済み）と、データセットを無視したオーケストレーション（`run_geo.py` — Issue #4 で未解決）。
4. **評価指標は論文式と一致していない**（正規化の基準・語数定義・指数の分母）。実測で値の差を確認した。
5. **主観指標はデッドコードで動かない**。
6. ライセンスは Apache-2.0（商用可）。依存ライブラリに非商用制限は無い。唯一の制約はデータセットの CC BY-SA 4.0（ShareAlike）。
7. 上流の最終コード更新は 2025-01-19。以降の修正は期待できない。

---

## 18. 付録: ファイルの SHA-256（事実）

上流コミット `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` の作業ツリーで `shasum -a 256` を実行した結果。Phase 2 のプロヴェナンス検証（T2-1）でこの値を使う。

### 18.1 上流リポジトリ

| パス | SHA-256 |
|---|---|
| `src/generative_le.py` | `1a2a1c6654934e8d4fe64da016f753f506533d483831396df89bc042b230a601` |
| `src/geo_functions.py` | `215917e99aa5c30669168130e67a8cfc4bc2200708a04b3cf5d6247d39a83811` |
| `src/run_geo.py` | `00af7393ee0b548c5b52895a2399aa71c99bdd0e4c91eb19a846817f6c47ca09` |
| `src/search_try.py` | `d3c6871dbeb9a94ed408ef2c5c24ae34284b9e462bbde5b1be3f7b34ea436a03` |
| `src/utils.py` | `569baf8060d5a4a343da09f367cc6c9a746db19b0a700a0f70b42f0aea42bcea` |
| `requirements.txt` | `cbfab45a8c9a42ac329a41c8f3a5a66e999800e20693386db756a73dee0ffb65` |
| `LICENSE` | `1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6` |
| `geval_prompts/diversity_detailed.txt` | `9f7c664ef92919ff1eb3a9e45962344b2748e8e1c6b1245b2ddd92a2992bac51` |
| `geval_prompts/follow_detailed.txt` | `91010d2ab645de7b3027035084c58f0d545345cb5254193ac70fdde0c66b14eb` |
| `geval_prompts/influence_detailed.txt` | `e58e0ed8cf12a97fda4e5b7d119682615e6229f8d6bd082edb745dd680ea53fb` |
| `geval_prompts/relevance_detailed.txt` | `c8ad9b0d906fd04ab1f35f33fac93eed07547f0b99d899a60f826e3452ce7dbe` |
| `geval_prompts/subjcount_detailed.txt` | `15914f0653a1e9628cd753d9bbe65a094427e06e6deed3979de86875054aa5a6` |
| `geval_prompts/subjpos_detailed.txt` | `bc60ddb54c62f185a66b4a06afe0ce91ed0043a1daf53a6a04f350127c4b4d60` |
| `geval_prompts/uniqueness_detailed.txt` | `d811eae1d099c4e002d47a3640adc876cbefb1bbea3be13a7b4ce3dc99208228` |

### 18.2 データセット（revision `d60a5051227ab4b7e8f63429a3d25a574a827f9f`）

| ファイル | SHA-256 |
|---|---|
| `test.jsonl` | `33d721e7e779f9ac71892893680954bc8c5bbc4441effc6e11cc8e8c52ea55a6` |
| `train.jsonl` | `07898632d6e2e0a1ba5c73f1d2d719bd5475bdd85579c81d0be54d487aa2d160` |
| `val.jsonl` | `9a4cf00a1b28317701bb6af06df1ab7232bb2276d3d23c94e4d939c77e2dfe23` |
| `GEO-bench.jsonl` | `c6c3b28b56b930d9ee4762c4108239f5d5593a350d315232065e69180c7ca82d` |
| `README.md` | `a296646b051cb3d856b9f3c6911e4bbb2046f85f7e77c5a939f4e3649634c7f4` |

### 18.3 ローカルの調査用キャッシュ（リポジトリ外）

| パス | 内容 |
|---|---|
| `~/.cache/qigeo-upstream/geo/` | 上流のクローン（コミット `c9e985f`） |
| `~/.cache/qigeo-upstream/hf/` | データセットの JSONL（約 168 MB） |

不要になったら削除してよい。リポジトリ内には未追跡の巨大ディレクトリを作っていない。
