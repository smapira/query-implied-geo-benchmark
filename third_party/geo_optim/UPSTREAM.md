# Upstream Provenance — GEO-optim/GEO

`third_party/geo_optim/` 配下の vendored ファイルの取得元・SHA-256・変更状況を記録する。
`tools/verify_provenance.py` は本書の「Vendored ファイル一覧」の表を読み、記録された
SHA-256 と実ファイルが一致することを検証する。

| 項目 | 値 |
|---|---|
| 取得元 URL | https://github.com/GEO-optim/GEO |
| 固定コミット | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` |
| 取得日 | 2026-12-20 |
| ライセンス | Apache License 2.0（全文は `third_party/geo_optim/LICENSE`） |
| 上流 `LICENSE` の SHA-256 | `1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6` |

> 注意（ADR 0001 §6）: 上流 `LICENSE` 末尾の著作権者行は
> `Copyright [yyyy] [name of copyright owner]` の未記入テンプレートのまま（189 行目）。
> 著作権者名はリポジトリ上に明示されていないため、帰属表示は git 履歴
> （Pranjal Aggarwal / Vishvak Murahari）と README の BibTeX を根拠に
> `THIRD_PARTY_NOTICES.md` へ記載している。

> 注意（改行コード）: 上流 `LICENSE` は CRLF 改行で保存されている。Delta の worktree
> 複製やマージで LF に正規化されると生バイトの SHA-256 は `c71d239d…` になる。
> `verify_provenance.py` は、生バイトの SHA-256 が一致しない場合に改行を CRLF へ
> 正規化したバイト列でも照合する（改行コード差のみを許容し、内容の改変は検出する）。
> テストも同様に CRLF 正規化後の SHA-256 で比較する。

## 変更種別

| modification | 意味 |
|---|---|
| `none` | 上流ファイルとバイト一致（無改変） |
| `imports_adjusted` | 関数本体は無改変で、import 行とモジュール先頭の docstring のみ調整 |
| `extracted` | 上流ファイルから文字列・テンプレートをそのまま抽出（上流の部分文字列と一致） |

## 変更履歴

初回取り込みは 2026-12-20、上流コミット `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888`。
現在の変更履歴は全ファイルとも初回取り込みのみで、その後の変更はない。
変更を加える場合は、下表の `modification`・`sha256`・`note` を更新すること。

## Vendored ファイル一覧

各行の列の意味:

- `path`: 本リポジトリ内の `third_party/geo_optim/` からの相対パス
- `upstream_path`: 取得元リポジトリ内のパス
- `sha256`: ローカルファイルの SHA-256
- `commit`: 取得元のコミット SHA
- `acquired`: 初回取り込み日
- `modification`: 上記「変更種別」のいずれか
- `note`: 取り込み元の関数・行・用途の補足

<!-- provenance-manifest -->
| path | upstream_path | sha256 | commit | acquired | modification | note |
|---|---|---|---|---|---|---|
| `LICENSE` | `LICENSE` | `1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。Apache-2.0 全文。 |
| `metrics_objective.py` | `src/utils.py` | `1607531ad6f63f94e81a51522311032edcc80942abae5a0af23d0a50e2d9e7ea` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `imports_adjusted` | 初回取り込み。`get_num_words`, `extract_citations_new`, `impression_wordpos_count_simple`, `impression_word_count_simple`, `impression_pos_count_simple`, `impression_para_based`（上流 24-115 行）を保存。関数本体は無改変、モジュール docstring と import 行のみ調整。 |
| `prompts/answer_prompt.txt` | `src/generative_le.py` | `697fa43a6582c62decd1b8d7a586ad945b0c32553ba53cbb50f88e71096574f9` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`query_prompt`（上流 7-13 行）を抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods/authoritative.txt` | `src/geo_functions.py` | `275a32b5ee6b5eb80e6bc5ba4a3ecf6ad7e33b653d5294113665dfd63dc40354` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`authoritative_optimization_mine` の `user_prompt` テンプレートを抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods/cite_sources.txt` | `src/geo_functions.py` | `77c94ab85f2888b67a7e5ab09d16f3fb16df613b2d786a5eee3071c966f95877` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`citing_credible_sources_mine` の `user_prompt` テンプレートを抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods/easy_to_understand.txt` | `src/geo_functions.py` | `5f1231ba8981992135d7a88d00ce2e17c81185038e3ac29765cb045249821b7f` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`simple_language_mine` の `user_prompt` テンプレートを抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods/fluency_optimization.txt` | `src/geo_functions.py` | `f817db8b519fd416f760ab0ddda2fca3958a61d3c7453837473abcd4194c82eb` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`fluent_optimization_gpt` の `user_prompt` テンプレートを抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods/keyword_stuffing.txt` | `src/geo_functions.py` | `17b27aeaf79d28cdc7cd17062823c904fb92d7346a8e3ac187e0460559d3b846` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`seo_optimize_mine2` の `user_prompt` テンプレートを抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods/quotation_addition.txt` | `src/geo_functions.py` | `28be457cea611f6c2f4e279e0c2df8d3a91cfd675292392e0b08d93f2ae4ca04` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`more_quotes_mine` の `user_prompt` テンプレートを抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods/statistics_addition.txt` | `src/geo_functions.py` | `6aea94be0dfe937d7475f5771cadb6ad72b9fbde0335bec9c13f1dcfa4f8f6d1` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`stats_optimization_mine` の `user_prompt` テンプレートを抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods/technical_terms.txt` | `src/geo_functions.py` | `dced2b5f6e56a8de725bef4f6a42dfb00d4252b65bf152a5f9119dd112c889f8` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`technical_terms_mine` の `user_prompt` テンプレートを抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods/unique_words.txt` | `src/geo_functions.py` | `1186170698ba82e77c06cf9fefcfa60625377c4917686efb76c131f9b48b53bb` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`unique_words_optimization_gpt` の `user_prompt` テンプレートを抽出。上流の部分文字列と一致。 |
| `prompts/geo_methods_system_prompt.txt` | `src/geo_functions.py` | `df35d1860aa52274607cda18d8aab8ab364dd0097ec030dd8cbb9837494bd892` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `extracted` | 初回取り込み。`COMMON_SYSTEM_PROMPT` の文字列リテラル（9 手法共通の system プロンプト）を抽出。上流の部分文字列と一致。 |
| `prompts/geval/diversity_detailed.txt` | `geval_prompts/diversity_detailed.txt` | `9f7c664ef92919ff1eb3a9e45962344b2748e8e1c6b1245b2ddd92a2992bac51` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。 |
| `prompts/geval/follow_detailed.txt` | `geval_prompts/follow_detailed.txt` | `91010d2ab645de7b3027035084c58f0d545345cb5254193ac70fdde0c66b14eb` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。 |
| `prompts/geval/influence_detailed.txt` | `geval_prompts/influence_detailed.txt` | `e58e0ed8cf12a97fda4e5b7d119682615e6229f8d6bd082edb745dd680ea53fb` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。 |
| `prompts/geval/relevance_detailed.txt` | `geval_prompts/relevance_detailed.txt` | `c8ad9b0d906fd04ab1f35f33fac93eed07547f0b99d899a60f826e3452ce7dbe` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。 |
| `prompts/geval/subjcount_detailed.txt` | `geval_prompts/subjcount_detailed.txt` | `15914f0653a1e9628cd753d9bbe65a094427e06e6deed3979de86875054aa5a6` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。 |
| `prompts/geval/subjpos_detailed.txt` | `geval_prompts/subjpos_detailed.txt` | `bc60ddb54c62f185a66b4a06afe0ce91ed0043a1daf53a6a04f350127c4b4d60` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。 |
| `prompts/geval/uniqueness_detailed.txt` | `geval_prompts/uniqueness_detailed.txt` | `d811eae1d099c4e002d47a3640adc876cbefb1bbea3be13a7b4ce3dc99208228` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。 |
| `reference/generative_le.py` | `src/generative_le.py` | `1a2a1c6654934e8d4fe64da016f753f506533d483831396df89bc042b230a601` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。参照用コピー（import しない）。 |
| `reference/geo_functions.py` | `src/geo_functions.py` | `215917e99aa5c30669168130e67a8cfc4bc2200708a04b3cf5d6247d39a83811` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。参照用コピー（import しない）。抽出プロンプトの照合用。 |
| `reference/utils.py` | `src/utils.py` | `569baf8060d5a4a343da09f367cc6c9a746db19b0a700a0f70b42f0aea42bcea` | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` | `2026-12-20` | `none` | 初回取り込み。上流とバイト一致。参照用コピー（import しない）。AST 一致検証用。 |

## 検証方法

```sh
uv run python tools/verify_provenance.py
```

- 標準出力・終了コード: 全ファイル一致なら `OK: ...` を出して exit 0。不一致・欠落・未記録ファイルがあれば
  該当パスを `FAIL: ...` として出力して exit 1。
- 別のルートやマニフェストを検証する場合: `--root <dir>` / `--manifest <path>` を指定する。
- ライセンス本文の検査、帰属表示の検査は `tests/unit/test_provenance.py` が行う。
