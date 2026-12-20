# Third-Party Notices

本リポジトリには、以下の第三者プロジェクトのソースコードおよびプロンプト資産が含まれる。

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
