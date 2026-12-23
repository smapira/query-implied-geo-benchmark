---
name: qigeo-page-review
description: ユーザーの Web ページを QI-GEO のページ評価ツール（query-implied-geo-benchmark）で評価し、推定検索意図・推定された不足・追記案をユーザーに見せ、フィードバックシート（YAML）を記入・検査する。ユーザーが自分のページを QI-GEO で試して感想を返したいとき、または AI エージェントがフィードバック収集（issue #40・protocol §13.5）を手伝うときに使う。
---

# QI-GEO ページ評価とユーザーフィードバックの記録

このスキルは、ユーザー（またはその依頼）でページ評価ツールを 1 回実行し、結果を
ユーザーに説明し、**ユーザー本人のフィードバック**を所定の YAML シートに記録して
検査する。QI-GEO の手法・プロンプト・判定基準は変えない。記事も書き換えない。

- ツール: `benchmarks/live/page_report.py`（任意 URL のページ評価）
- フィードバック: `configs/user-feedback-template.yaml` → `experiments/user_feedback/<feedback_id>.yaml`
- 説明と選択肢の意味: `docs/user-feedback.md`（記入例: `configs/user-feedback-example.yaml`）

## 絶対に守るルール

- **許可のあるページだけ**評価する（自分のページ、または評価の許可を得た公開ページ）。
  ログインが必要なページ・ローカルファイル・他人のページを勝手に評価しない。
- **API キーをファイル・出力・チャット・シートに書かない**。`OPENAI_API_KEY` は
  環境変数で受け取る（例: `set -a; . ./.env; set +a`）。キーの値を表示しない。
- **実 API を呼ぶ前に、費用の目安と実行内容をユーザーに伝え、同意を得る**。
  目安: `--optimize` だけなら 約 0.05〜0.13 USD、`--live --force-search` を付けると
  追加 約 0.1〜0.2 USD（既定の上限は 0.5 USD/実行、`--budget-usd` で変更可）。
  意図を増やした場合（`--max-intents N`）は、意図 N 本 × `web_search` $10/1k calls =
  1 クエリ $0.01 ＋ 回答ごとの LLM 費用だけ増える（例: 8 本なら `web_search` だけで
  約 $0.08、`--repetitions` を増やすとその倍）。
  勝手に繰り返し実行しない（再試行は費用がかさむ）。
- **フィードバックはユーザー本人の意見**。代筆・推測で埋めない。分からない項目は
  `unsure` にし、必要ならユーザーに聞く。自由記述はユーザーの言葉を尊重する。
- **シートに書かないもの**: 氏名・連絡先・公開したくない URL・ページ本文・回答本文・
  個人情報。`tester` は匿名 ID か役割だけ。`feedback_id` はファイル名と合わせる。
- **シートとレポートは `experiments/` のみ**（`.gitignore` 対象、コミットしない）。
- **レポートに無い数値・引用・URL・出典を作らない**。数値は生成された
  `page_report.md` から読む。推測で埋めない。
- **記事を編集しない**。追記案は提案であり、サイト側のコンテンツゲートと人手の
  レビュー（保護セクションは特に）が必要、と伝える。

## 手順

### 1. 前提を確認する

リポジトリルート（`pyproject.toml` と `benchmarks/live/page_report.py` がある場所）で
作業する。未取得なら公開リポジトリを clone して依存を同期する（ネットワークが必要）。

```sh
git clone https://github.com/smapira/query-implied-geo-benchmark.git
cd query-implied-geo-benchmark
uv sync --locked
```

`uv` と API キーを確認する。キーが無ければ実 API は呼ばず、ユーザーに環境変数で
渡してもらう（キーをファイル・チャットに書かない）。

```sh
uv --version
test -n "$OPENAI_API_KEY" && echo "OPENAI_API_KEY is set" || echo "OPENAI_API_KEY is NOT set"
```

### 2. 対象とオプションをユーザーに確認する

確認すること:

- 対象 URL（`http` または `https` の絶対 URL）と、評価の許可・公開ページかどうか。
- どの機能を使うか:
  - `--optimize`: QI-GEO 段階 01〜08 を 1 回実行し、推定検索意図（§2）・推定された
    不足（§4）・追記案（§5）を出す。**推奨**（これだけでフィードバックの 3 層が
    そろう）。
  - `--live --force-search`: 生成AI検索（OpenAI `web_search`）で引用状況（§3）も測る。
    追加費用がかかる。付けない場合は `--live` を付けない。
  - `--heading-baseline`: 見出し・FAQ 由来のクエリ（参考値）を `--live` に足す。
    **ユーザーが明示的に求めたときだけ**付ける（既定では付けない）。
  - `--query "<実際の検索語>"` / `--queries <ファイル>`: ユーザーが実際に使う検索語を
    持っている場合の任意の比較（QI-GEO 推定より優先される）。
  - `--max-intents <N>`（既定 5）/ `--max-gaps <N>`（既定 5）: 推定検索意図（段階
    05.5）とギャップ（段階 06〜07。検出プロンプトとランキング）の上限。**既定は 5
    のまま**で、増やすと QI-GEO の 1 回の出力が多くなり、`--live` のクエリ数（最大
    `--max-queries`、既定 10）と費用も増える（意図 N 本 × `web_search` $10/1k calls
    = 1 クエリ $0.01 ＋ 回答ごとの LLM 費用）。**ユーザーが「もっと意図がほしい」と
    明示したときだけ**使う。既定以外の値は事前登録の H1/H2 評価候補（上位 5 ギャップ）
    とは別の**参考値**で、レポートにその旨の注記が出る（差し替わるのはプロンプトの
    上限の数値だけで、構成・既定の閾値・ガードレール・`max_tokens_per_call` は
    変えない）。
  - `--budget-usd <USD>`: 費用上限（既定 0.5）。
- 費用の目安と上限。実行してよいか。

### 3. dry-run で確認する（ネットワーク・API なし）

```sh
uv run python benchmarks/live/page_report.py --url <URL> --optimize --dry-run
# --live --force-search を付ける場合も同じフラグで --dry-run
```

`dry_run=true ...` の計画をユーザーに示す。エラー（URL 不正など）はここで直す。

### 4. 実行する

```sh
set -a; . ./.env; set +a    # .env がある場合だけ（OPENAI_API_KEY）
uv run python benchmarks/live/page_report.py --url <URL> --optimize
# 引用状況も測る場合:
# uv run python benchmarks/live/page_report.py --url <URL> --optimize --live --force-search
```

標準出力の末尾に `run_id=... manifest=... results=... report=experiments/<run_id>/page_report.md`
が出る。`run_id` と `report` のパスを記録する。失敗時は stderr の内容を読み、原因
（URL 不正・ページ取得失敗・API キー・予算超過など）をそのままユーザーに伝える。

### 5. レポートを読んでユーザーに説明する

`experiments/<run_id>/page_report.md` を読む。伝えること:

- §1 基本情報（対象 URL、本文文字数、見出し数、FAQ 数、本文 SHA-256、`run_id`、
  上限（`max_intents` / `max_gaps`。既定以外なら「既定値以外の上限で実行」の注記もある）。
- §2 QI-GEO が推定した検索意図（`#`・意図・検索クエリ・根拠・アンカー・信頼度）。
- §2 の「検索クエリ」は `--live` の既定クエリにも使われる（`--query` / `--queries` を
  渡した場合はそちらが優先）。
- §3 引用状況（`--live` のときだけ）: web_search を実行した回答の分母、対象 URL・
  同一サイトの引用率、引用シェア、引用元ドメイン。`web_search_calls` が 0 の回答は
  分母から除外される。`--force-search` を付けないとモデルが検索しないことがある。
- §4 推定された不足（`#`・概念・何が足りないか・根拠・アンカー・信頼度・支持エンティティ）。
- §5 追記案（`--optimize` のみ）: `#`・対応する不足・アンカー・状態（適用/破棄）・
  理由・要人手レビュー・追記案。**提案であり、記事は変わっていない**。自動採用は
  ガードレールを通過したものだけで、保護セクションは自動採用されない。
- §6 費用（記録額、単価の前提値）と限界。

**限界も正直に伝える**（レポート §6 にも書かれている）:

- このツールの QI-GEO は H1〜H4 がすべて不支持・改善の証拠なしの段階にある
  （2026-12-22 時点、protocol §11）。だからユーザーのフィードバックを集めている。
- 推定検索意図は QI-GEO の段階 05.5 が文書から推定した意図と短い検索クエリ
  （評価クエリ・利用者クエリは使わない）で、実際の検索語と一致するかは未検証。
- 1 回の実行の結果であり、QI-GEO は非決定的（温度 0.7）。単一ページ・少サンプルで
  統計的な検定はしていない。
- 引用の有無は回答モデル・時点・地域で変わる。引用率の差の有意性は評価できない。

### 6. フィードバックをユーザーに聞く

**ユーザー本人の回答だけ**を記録する。1 つずつ、またはまとめて聞いてよい。項目は
レポートの `#` に対応させる。

- §2 の各意図（`intents[]`）: `item` はレポートの `#`、必要なら `text` に短い引用。
  - `is_intent`: そのページが答えるべき意図か（`yes` / `no` / `partial` / `unsure`）
  - `would_search`: 実際の利用者が検索しそうか（同上）
  - `already_in_headings`: 見出し・FAQ に既にある内容か（同上）
  - `note`: 自由記述
- §4 の各不足（`gaps[]`）: `item` はレポートの `#`。
  - `grounded`: 文書に根拠があるか（事実の創作が無いか）
  - `already_present`: 既に書かれている内容か
  - `is_missing`: 足りない情報か
  - `note`
- §5 の各追記案（`proposals[]`）: `item` はレポートの `#`。`--optimize` で出たもの。
  - `decision`: `approve`（そのまま使える）/ `reject`（使えない）/ `unsure`
  - `reason`: 1 つ選ぶ（`grounded` / `rewording`（既出内容の言い換え） /
    `not_in_article`（記事に無い主張）/ `fabricated_number_or_citation` /
    `protected_section`（保護セクションで人手確認）/ `off_topic` / `other`）
  - `note`
- 全体（`overall`）:
  - `usefulness`: 1（役に立たない）〜 5（とても役に立つ）の整数
  - `would_use_again`: `yes` / `no` / `unsure`
  - `most_useful_layer`: `intents` / `gaps` / `proposals` / `none` / `unsure`
  - `comment`: 感想（1〜3 文）
- 自由記述:
  - `missed_intents`: ツールが出さなかったが、答えるべきだと思う意図（リスト）
  - `actual_queries`: 実際にこのページに来る人が使いそうな検索語（リスト）
  - `other_comments`: ツール全体への要望など

すべてを埋める必要はない。分からない項目は `unsure` にする。レポートに無い項目を
作らない（無い層は空リスト `[]`）。`--optimize` を付けなかった場合の `proposals` は `[]`。

### 7. シートを書く

```sh
mkdir -p experiments/user_feedback
cp configs/user-feedback-template.yaml experiments/user_feedback/<feedback_id>.yaml
```

- `feedback_id`: 一意な ID（例: `trial-20261223-<short>`）。**ファイル名と合わせる**。
- `date`: 今日（UTC）を `YYYY-MM-DD`。
- `tester`: 匿名 ID または役割（氏名・連絡先は書かない。ユーザーに確認する）。
- `role`: 例 `content_editor` / `marketer` / `engineer` / `other`。
- `run_id`: レポートの `run_id`。
- `tool_commit`: `git rev-parse --short HEAD` の値（失敗なら `unknown`）。
- `usage`: `target_kind`（`own_page` / `public_page` / `sample` / `other`）、
  `flags`（付けたフラグ: `optimize` / `live` / `force_search` / `heading_baseline`）、
  `page_public`（`true` / `false`）。
- 既存のフィードバックファイルを上書きしない。不明なキーを追加しない（検査でエラー）。

### 8. 検査して集計する（費用 0・API 不要）

```sh
uv run python benchmarks/live/user_feedback.py validate experiments/user_feedback/<feedback_id>.yaml
# 出力が OK: なら完了。error: はメッセージに従って直す（date は YYYY-MM-DD、enum、必須キー、item の重複）。
# 他のシートと合わせて集計する場合だけ:
uv run python benchmarks/live/user_feedback.py summarize experiments/user_feedback/*.yaml \
  --output experiments/user_feedback/summary.md
```

### 9. ユーザーに結果を返す

伝えること: レポートのパス（`experiments/<run_id>/page_report.md`）、フィードバック
シートのパス、`run_id`、記録費用（USD・単価は前提値）。シートの共有はユーザーの
指示に従う（集計だけ公開し、自由記述は非公開が既定）。記事は変更していないこと、
追記案を使うならサイト側のコンテンツゲートを通すことを伝える。

## よくある詰まり

- **API キーが無い**: 実行しない。ユーザーに環境変数で渡してもらう（`set -a; . ./.env; set +a`
  など。キーの値を表示・保存しない）。
- **ページが取得できない**: 403 / 404 / タイムアウトをそのまま伝える。ログインが
  必要なページ・ローカルファイルは対象外。
- **予算で中止された**: `--budget-usd` を上げるかはユーザーに確認する。途中までの
  結果は `experiments/<run_id>/` に残る。
- **`--live` を付けたのに検索されない回がある**: レポートは `web_search_calls > 0` の
  回答だけを分母にしている（注記あり）。引用率を測りたいなら `--force-search`。
- **見出し由来のクエリも見たいと言われた**: 明示されたときだけ `--heading-baseline`
  （参考値・既定では出ない）。実際の検索語があるなら `--query` で渡す。
- **同じページを再実行したい**: QI-GEO は非決定的なので結果が変わりうる。費用が
  かかるため、ユーザーに確認してから。
- **§2 が「(検出なし)」で `--live` のクエリが 0 本になった**: 段階 05.5 が検索意図を
  返さなかった（LLM の失敗・空応答など。診断の `intents.call_records` を確認する）。
  QI-GEO を再実行するか（費用はユーザーに確認）、ユーザーのクエリを `--query` で渡す。
  `--max-intents` を増やしても同じで、ギャップへはフォールバックしない。
- **もっと意図がほしいと言われた**: `--max-intents <N>`（既定 5）で増やせる。ただし
  1 回の応答は `max_tokens_per_call`（1024）の範囲に収めるので、増やすと後ろの意図が
  切れることがある（`--max-gaps` を増やすと段階 06 の応答も切れうる。診断の
  `intents.call_records` / `gaps.call_records` を見る）。`--max-intents` が
  `--max-queries` を超えると `--live` のクエリは `--max-queries` で頭打ちになり、
  変換しなかった意図の件数がレポート §3 と `page_manifest.json` の
  `intent_truncation` に出る。既定以外の値は参考値（事前登録の H1/H2 は上位 5 ギャップ）。

## 参照ファイル

- `docs/user-feedback.md` — 手順・項目・選択肢・記入ルール・集計の読み方
- `configs/user-feedback-template.yaml` — 記入シート（schema version 1）
- `configs/user-feedback-example.yaml` — 記入例（架空のサンプルページ）
- `benchmarks/live/user_feedback.py` — `validate` / `summarize`
- `benchmarks/live/page_report.py` — ページ評価ツール
- `docs/cli-guide.md` — コマンドの入力・出力・費用
- `docs/live-validation-protocol.md` §13.5 — ユーザーフィードバックの位置づけ
