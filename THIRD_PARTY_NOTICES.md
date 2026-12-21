# Third-Party Notices

本リポジトリには、以下の第三者プロジェクトのソースコードおよびプロンプト資産が含まれる。また、QI-GEO の独立実装にあたって参照した論文の帰属表示を末尾に記載する。

## GEO-optim/GEO

| 項目 | 内容 |
|---|---|
| 上流リポジトリ URL | https://github.com/GEO-optim/GEO |
| 固定コミット | `c9e985f2bc4b539a01e8e9d226ff2a3d8d29a888` |
| ライセンス | Apache License 2.0（Apache-2.0） |
| ライセンス全文 | `third_party/geo_optim/LICENSE`（上流 `LICENSE` とバイト一致） |
| 著者 | Pranjal Aggarwal, Vishvak Murahari ほか |
| 取得日 | 2026-12-20 |
| 詳細（ファイル別 SHA-256・変更種別） | `third_party/geo_optim/UPSTREAM.md` |

### 著者と帰属表示の根拠

上流リポジトリの git 履歴上のコミット著者は Pranjal Aggarwal と Vishvak Murahari。
上流 README の Citation（BibTeX）には次の著者が記載されている:

- Pranjal Aggarwal
- Vishvak Murahari
- Tanmay Rajpurohit
- Ashwin Kalyan
- Karthik R Narasimhan
- Ameet Deshpande

上流 `LICENSE` 末尾の著作権者行は `Copyright [yyyy] [name of copyright owner]` の
未記入テンプレートのまま（189 行目）で、著作権者名はリポジトリ上に明示されていない。
そのため本リポジトリでは、上記の git 履歴と BibTeX を根拠に著者を記載する（ADR 0001 §6）。

### 取り込んだ資産の概要

- 客観指標 6 関数（`get_num_words`, `extract_citations_new`,
  `impression_wordpos_count_simple`, `impression_word_count_simple`,
  `impression_pos_count_simple`, `impression_para_based`）:
  `third_party/geo_optim/metrics_objective.py`
- GEO 手法プロンプト 9 ファイル: `third_party/geo_optim/prompts/geo_methods/*.txt`
- G-Eval プロンプト 7 ファイル: `third_party/geo_optim/prompts/geval/*.txt`
- 回答生成プロンプト 1 ファイル: `third_party/geo_optim/prompts/answer_prompt.txt`
- 参照用コピー 3 ファイル: `third_party/geo_optim/reference/*.py`（import しない。抽出・AST 検証用）
- ライセンス全文: `third_party/geo_optim/LICENSE`

### 変更の有無

変更あり（以下のとおり限定）:

- `third_party/geo_optim/metrics_objective.py` は上流 `src/utils.py` から 6 関数を抽出したもの。
  関数本体は無改変で、モジュール先頭の docstring と import 行のみ調整している
  （変更種別 `imports_adjusted`）。
- `third_party/geo_optim/prompts/geo_methods/*.txt` と
  `third_party/geo_optim/prompts/answer_prompt.txt` は、上流ファイルから文字列を
  そのまま抽出したもの（変更種別 `extracted`。上流の部分文字列と一致）。
- `LICENSE`、`reference/*.py`、`prompts/geval/*.txt` は上流とバイト一致（変更種別 `none`・無改変）。

ファイルごとの SHA-256、上流パス、取得コミット、変更種別は
`third_party/geo_optim/UPSTREAM.md` に記録している。

### データセット（GEO-Bench）について

GEO-Bench（Hugging Face `GEO-Optim/geo-bench`）は **CC BY-SA 4.0** で提供されている。
本リポジトリは GEO-Bench のデータ内容を**含まない・再配布しない**。データは実行時に
ローカル環境へ取得する前提とし、テストフィクスチャは自作の合成データのみを使う
（ADR 0001 §6、決定事項 U3 / U10）。したがって CC BY-SA 4.0 の継承義務は
リポジトリ内のファイルに波及しない。上流 `docs/`（Nerfies テンプレート、CC BY-SA 4.0）も
取り込んでいない。

## Query Implied Generative Engine Optimization（QI-GEO）論文

本リポジトリの QI-GEO 実装（`src/qigeo/optimizers/qi_geo/`）は、以下の論文の記述に基づく
独立実装・独立検証である。論文の本文・図表・プロンプト・コードは取り込んでいない。

| 項目 | 内容 |
|---|---|
| 論文 | Query Implied Generative Engine Optimization |
| 著者 | Shilpa Ramakrishna, William B. Andreopoulos（San Jose State University） |
| 出典 | arXiv:2609.27845v1 [cs.IR]（2026-08-19 公開、8 ページ） |
| URL | https://arxiv.org/abs/2609.27845 |
| ライセンス | CC BY 4.0（https://creativecommons.org/licenses/by/4.0/） |
| 実装との関係 | 本リポジトリの QI-GEO 実装は §IV.B〜E の記述から独立に自前実装したもので、論文の図表・本文・プロンプト・コードの複製を含まない |
| 非関与 | 著者および San Jose State University とは関係のない独立実装・独立検証。著者による承認・関与はない |
| 関連する修士プロジェクト | SJSU ScholarWorks ETD 1755（DOI: 10.31979/etd.2puc-f7uh）。本文は 2027-05-22 まで公開制限のため未参照で、本リポジトリは arXiv 版 v1 のみを一次資料とする |
| 再現結果 | 本リポジトリの実測値。論文の主張値ではない（`docs/reproduction-protocol.md` §8） |

論文を引用・翻訳・図表転載する場合は、CC BY 4.0 に従い著者・出典・ライセンスを表示し、
改変がある場合はその旨を明示する。
