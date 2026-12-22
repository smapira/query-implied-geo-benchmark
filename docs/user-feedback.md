# ユーザーフィードバックの手順と形式

QI-GEO のページ評価ツール（`benchmarks/live/page_report.py`）を実際に使った人に、
出力（推定検索意図・推定された不足・追記案）を見てフィードバックをもらうための
手順と形式。issue #40（検証設計の再構築）・`docs/live-validation-protocol.md`
§13.5 の「ユーザーに実際に使ってもらい、フィードバックをもらう」に対応する。

- 記入シートの雛形: `configs/user-feedback-template.yaml`
- 記入例（架空のサンプルページ）: `configs/user-feedback-example.yaml`
- 形式の検査・集計: `benchmarks/live/user_feedback.py`（LLM なし・費用 0）

## 目的

いままでの検証は、オーナーと LLM 判定だけだった（H1〜H4 はすべて不支持・改善の
証拠なし、protocol §11）。実際にツールを使う人に 3 層の出力（§2 推定検索意図、
§4 推定された不足、§5 追記案）を見てもらい、次の 3 つを知りたい。

1. 推定検索意図は、そのページが答えるべき問いになっているか。実際に検索されそうか。
2. 推定された不足は、本当に足りない情報か。既に書かれていることを繰り返していないか。
3. 追記案は、そのまま使えるか。使えないなら理由は何か。
4. ツールが出さなかった意図や、実際に使いそうな検索語（自由記述）。

このフィードバックは**探索的な材料**として扱う（少人数・定性）。事前登録された
統計的な検証ではなく、事後の確認には別のデータを使う（protocol §13.5）。

## 手順

1. 対象ページを評価する（ページの所有者の許可を得たページ、または配布されたサンプル
   ページ。公開したくない URL はシートに書かない）。

   ```sh
   set -a; . ./.env; set +a    # OPENAI_API_KEY を環境変数で渡す（キーはファイルに書かない）
   # 推定検索意図・不足・追記案（QI-GEO 段階 01〜08）
   uv run python benchmarks/live/page_report.py --url <URL> --optimize
   # 生成AI検索での引用状況も見る場合（任意・追加費用 約 0.1〜0.2 USD/実行）
   uv run python benchmarks/live/page_report.py --url <URL> --live --force-search
   ```

   出力は `experiments/<run_id>/page_report.md`（`experiments/` は Git 管理外）。
   レポートの節番号は、このシートの層と対応する。§2 の検索クエリは `--live` の
   既定クエリにも使われる（`--query` / `--queries` を渡した場合はそちらが優先）。

   | レポートの節 | シートのキー | 内容 |
   |---|---|---|
   | §2 QI-GEO が推定した検索意図 | `intents` | 推定検索意図（番号 `#` は `item` に対応。段階 05.5 の意図・検索クエリ・根拠・アンカー・信頼度） |
   | §4 推定された不足（情報ギャップ） | `gaps` | 何が足りないと推定したか・根拠（番号 `#`） |
   | §5 追記案（`--optimize` のみ） | `proposals` | 追記案と状態（番号 `#`） |
   | §6 費用と限界 | — | 費用・限界の注意書き |

2. シートをコピーして記入する。

   ```sh
   mkdir -p experiments/user_feedback
   cp configs/user-feedback-template.yaml experiments/user_feedback/<feedback_id>.yaml
   # エディタで記入する（feedback_id はファイル名と合わせる）
   ```

3. 形式を検査して、集計する（費用 0・API 不要）。

   ```sh
   uv run python benchmarks/live/user_feedback.py validate experiments/user_feedback/<feedback_id>.yaml
   uv run python benchmarks/live/user_feedback.py summarize experiments/user_feedback/*.yaml \
     --output experiments/user_feedback/summary.md
   ```

4. シートは `experiments/user_feedback/` に置いて共有する（Git にはコミットしない）。
   集計結果（`summary.md`）だけを公開する場合は、シートの自由記述に個人情報が
   無いことを確認してから。

## AI エージェントに任せる場合

ユーザーの AI エージェントがこの手順を代行できるよう、配布用のスキルファイルを置いて
いる: `skills/qigeo-page-review/SKILL.md`（使い方は `skills/README.md`）。エージェントは
スキルに従って `page_report.py` を実行し、レポートを説明したうえで、**ユーザー本人の
回答だけ**をシートに記入し、`validate` で検査する。API キー・費用・プライバシーの
ルールは `docs/user-feedback.md`（この文書）と同じ。

## 書いてはいけないもの

- 氏名・メールアドレス・電話番号などの連絡先（`tester` は匿名 ID か役割だけ）。
- 公開したくない URL（`run_id` と `usage.target_kind` だけを書く。URL の欄は無い）。
- ページ本文・回答本文・第三者から取得したテキスト。
- シートは `experiments/` のみ（`.gitignore` 対象）。API キーは環境変数のみ。

## 形式（schema version 1）

トップレベルは次のキーで固定（未知のキーは検査でエラーになる）。
雛形 `configs/user-feedback-template.yaml` にコメント付きで同じ説明を置いてある。

| キー | 値 | 説明 |
|---|---|---|
| `schema_version` | `1` | 形式の版 |
| `feedback_id` | 文字列 | 任意の ID（ファイル名と合わせる） |
| `date` | `YYYY-MM-DD` | 記入日 |
| `tester` | 文字列 | 匿名 ID または役割（氏名・連絡先は書かない） |
| `role` | 文字列 | 例: `content_editor` / `marketer` / `engineer` / `other` |
| `run_id` | 文字列 | `page_report` の出力にある `run_id` |
| `tool_commit` | 文字列 | 使ったリポジトリの git short sha（分からなければ `unknown`） |
| `usage` | マップ | `target_kind`（`own_page` / `public_page` / `sample` / `other`）、`flags`（付けたフラグのリスト: `optimize` / `live` / `force_search` / `heading_baseline`）、`page_public`（true / false） |
| `overall` | マップ | `usefulness`（1〜5 の整数）、`would_use_again`（`yes` / `no` / `unsure`）、`most_useful_layer`（`intents` / `gaps` / `proposals` / `none` / `unsure`）、`comment`（自由記述） |
| `intents` | リスト | レポート §2 の各意図（`item` はレポートの `#`）。キー: `item`・`text`（任意の短い引用）・`is_intent`・`would_search`・`already_in_headings`・`note` |
| `gaps` | リスト | レポート §4 の各不足。キー: `item`・`text`・`grounded`・`already_present`・`is_missing`・`note` |
| `proposals` | リスト | レポート §5 の各追記案。キー: `item`・`text`・`decision`・`reason`・`note` |
| `missed_intents` | 文字列リスト | ツールが出さなかったが、答えるべきだと思う意図 |
| `actual_queries` | 文字列リスト | 実際にこのページに来る人が使いそうな検索語 |
| `other_comments` | 文字列 | ツール全体への要望など |

### 選択肢（enum）

| フィールド | 値 | 意味 |
|---|---|---|
| `intents[].is_intent` | `yes` / `no` / `partial` / `unsure` | その文書が答えるべき意図か |
| `intents[].would_search` | `yes` / `no` / `partial` / `unsure` | 実際の利用者が検索しそうか |
| `intents[].already_in_headings` | `yes` / `no` / `partial` / `unsure` | 見出し・FAQ に既にある内容か |
| `gaps[].grounded` | `yes` / `no` / `partial` / `unsure` | 文書に根拠があるか（事実の創作が無いか） |
| `gaps[].already_present` | `yes` / `no` / `partial` / `unsure` | 既に書かれている内容か |
| `gaps[].is_missing` | `yes` / `no` / `partial` / `unsure` | 足りない情報か |
| `proposals[].decision` | `approve` / `reject` / `unsure` | そのまま使えるか |
| `proposals[].reason` | `grounded` / `rewording` / `not_in_article` / `fabricated_number_or_citation` / `protected_section` / `off_topic` / `other` | approve / reject の理由（1 つ） |

- `grounded`: 文書の範囲に根拠がある。
- `rewording`: 記事の既出内容の言い換え。
- `not_in_article`: 記事に無い主張。
- `fabricated_number_or_citation`: 数値・引用・URL・出典の創作。
- `protected_section`: 保護セクション（規制・法律・薬機法・指定薬物・安全性・安全・
  医療・用量・用法・副作用）で、人手の確認が要る。
- `off_topic`: ページの対象から外れている。
- `other`: その他（`note` に書く）。

## 記入の仕方（項目ごと）

- `item` はレポートの `#` 列の番号（1 から）。同じ層で番号を重複させない。
- `intents` / `gaps` / `proposals` は、レポートにある件数だけ項目を作る。無い層は
  空リスト `[]` にする（テンプレートの 1 件は消してよい）。
- すべての判定を埋める必要はないが、`validate` は各項目の必須キーと選択肢を検査する。
  分からないものは `unsure` にする。
- `text` はレポートからの短い引用（任意）。長い本文を貼らない。
- `--optimize` を付けないと `proposals` は出ない（その場合は `proposals: []`）。

## 記入例（抜粋）

`configs/user-feedback-example.yaml` は架空のサンプルページの例。

```yaml
schema_version: 1
feedback_id: "example-001"
date: "2026-12-23"
tester: "example-tester"
role: "content_editor"
run_id: "20261223T000000Z-00000000"
tool_commit: "unknown"
usage:
  target_kind: "sample"
  flags: ["optimize"]
  page_public: false
overall:
  usefulness: 4
  would_use_again: "yes"
  most_useful_layer: "intents"
  comment: "推定検索意図は参考になった。追記案はもう少し根拠が欲しい。"
intents:
  - item: 1
    text: "架空の素材Xの安全性"
    is_intent: "yes"
    would_search: "yes"
    already_in_headings: "no"
    note: "記事に無い観点だった"
gaps:
  - item: 1
    text: "素材Xの安全性試験の結果"
    grounded: "yes"
    already_present: "no"
    is_missing: "yes"
    note: ""
proposals:
  - item: 1
    text: "素材Xの安全性試験については、本ページの調査範囲では確認できていない。"
    decision: "approve"
    reason: "grounded"
    note: "記事の範囲を超えない"
missed_intents:
  - "素材Xの原料の産地"
actual_queries:
  - "素材X 安全性"
other_comments: ""
```

## 集計と読み方

`benchmarks/live/user_feedback.py summarize` は次を出す。

- シート数、対象種別、付けたフラグ、usefulness の平均と分布、また使うか、一番役立った層。
- §2 推定検索意図: `is_intent` / `would_search` / `already_in_headings` の件数。
- §4 推定された不足: `grounded` / `already_present` / `is_missing` の件数。
- §5 追記案: `decision` の件数、approve 率（approve / (approve + reject)）、`reason` の件数。
- `missed_intents`・`actual_queries` の一覧、自由記述（`feedback_id` 付き）。

注意:

- 少人数の定性フィードバックであり、統計的な検証ではない。件数が少ないときは
  割合を断定しない。事前登録された検証の代わりにしない（protocol §13.5）。
- `missed_intents` と `actual_queries` は、見出し・FAQ を見ずに作る「意図インベントリ」
  （protocol §13.3(a)）の材料として使う。ただし、フィードバックから得た語をそのまま
  正解データにすると、その後の検証が後知恵になる。使うときは事前登録の前に固定し、
  フィードバックとは別の集合として記録する。
- 個人情報と公開したくない URL はシートに書かない。シートは `experiments/` のみに
  置き、コミットしない（集計結果だけを公開する）。
