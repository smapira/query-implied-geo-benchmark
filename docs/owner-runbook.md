# オーナー向けランブック（QI-GEO 評価基盤）

この 1 枚で、オーナーが「いま環境とツールの機構が正しいか」をオフラインで確認し、費用の安い順に実測を進められるようにする。各コマンドの入出力の詳細は [cli-guide.md](cli-guide.md) を参照。背景（GEO / QI-GEO / この評価基盤の位置づけ）は [AGENTS.md](../AGENTS.md) §1、設計・判定基準・実測記録は [docs/live-validation-protocol.md](live-validation-protocol.md)、コマンド一覧と完了状況は [README.md](../README.md) §12 と [documents/qi-geo-checklist.md](../documents/qi-geo-checklist.md) を参照。

## このツールでできること

生成AI検索（ChatGPT・Perplexity など）の回答で、自社コンテンツが引用され目立つようにするための手法が GEO、検索クエリを明示的に与えずに文書そのものから「どんな検索意図に応えるべきか」を推定して局所的に書き足すのが QI-GEO です。このリポジトリは、QI-GEO を既存の GEO 手法（9 手法）や generic LLM と、同じ文書・同じクエリ・同じモデル・同じ指標（`citation_rate` / `pawc` / `word_count_impression` など）で比較する評価基盤です。オーナーは次の 3 つを確認できます。

1. `tools/doctor.py` で、API キーなし・費用 0・ネットワーク不要のまま「環境・設定・`experiments/` の状態・ツールの機構」が正しいかを確認する（`--online` を付けると実 LLM 最小スモークを 1 回だけ追加確認できる）。
2. 必要に応じて費用の安い順に実測（H1 → H2 → L2）を実行する。
3. 保護セクションのレビューや H1 の人手判定など、人手が要る工程を実施する。

## 前提

- Python 3.12 と `uv`（`.python-version` と `uv.lock`）。初回のみ `uv sync --locked`、GEO-Bench の取得（[README.md](../README.md) §11.4、初回約 87.6 MB）、必要なら NLTK の `punkt_tab` 取得（§11.3）を行う。
- 実 API には `OPENAI_API_KEY` を環境変数で渡す。ランナーは `.env` を自動読み込みしないので、`set -a; . ./.env; set +a` などで export する。キーの値はファイル・ドキュメント・結果に書かない（README §10・§12.4）。
- 主なコマンドは `Makefile` にショートカットがある（`make help`）。API を使う target は `.env` の `OPENAI_API_KEY` だけを読んで環境変数として渡す（値を表示しない）ので、シェルでの export は不要。例: `make doctor`、`make doctor-online`、`make page URL=https://example.com/page`、`make page-full URL=https://example.com/page`、`make h1`、`make h2-full`、`make geobench-dry`。`QUERIES=file.yaml` と `EXTRA="--heading-baseline"` で追加の引数を渡せる。
- `experiments/` は `.gitignore` 対象。実行結果・診断・候補文書・レビュー/盲検シート・記事本文・回答本文は `experiments/<run_id>/` にのみ保存され、コミットしない。
- 費用は `configs/pricing.yaml` の単価に基づく記録額（USD）。単価はサンプル・要確認（README §14.4）。目安: 実 LLM 最小スモーク 約 $0.03/回（上限 `budget_usd` 0.1 USD）、H1 約 $0.16/回（上限 1 USD）、H2 パイロット 約 $0.12（上限 1 USD）、H2 本実験 約 $1.31（上限 5 USD）、GEO-Bench 再現 約 $5.03（記録 5.02758975 USD、上限 15 USD/実行）、L2 は protocol §8（上限 15 USD は要承認）。実請求額は未確認。
- オフライン確認はネットワーク不要。実測は対象ページ取得と OpenAI API にネットワークが必要。

## ① まずオフライン確認（費用 0・API キー不要）

```sh
# 環境・設定・experiments/ の状態・ツールの機構をまとめて確認
uv run python tools/doctor.py

# pytest を省いて短時間で確認する場合
uv run python tools/doctor.py --skip-tests

# 機械可読（JSON）で出力する場合
uv run python tools/doctor.py --json
```

- 表示は 4 グループ（環境 → 設定の妥当性 → `experiments/` の状態 → 機構のオフライン演習）で計 22 項目。`--online` を付けると 5 グループ目 `[5/5] オンライン確認` が加わり計 23 項目になる（下記）。各項目に ✅ / ❌ と、失敗時は「次にやること」が出る。すべて ✅ なら exit 0、❌ があれば exit 1。
- 環境は `uv`・Python 3.12 と検証コマンド（`ruff check .`・`ruff format --check .`・`pytest -q`・`tools/verify_provenance.py`・`tools/check_docs_consistency.py`）。設定の妥当性は `configs/smoke.yaml`・`configs/real-smoke.yaml`・`configs/geobench-qi-geo.yaml`・`configs/default.yaml`・`configs/live-cbx*.yaml` の計 9 設定の `--dry-run` と、`configs/pricing.yaml`・`configs/live-cbx-queries.yaml` の読み込みで見る。
- 機構のオフライン演習は **一時ディレクトリのみ** を使い、リポジトリの `experiments/` を汚さない。合成データで (a) 保護セクションのレビュー（`export` → `approve` → `apply`）、(b) H1 人手判定（`export` × 2 → 合成 CSV → `score`）、(c) Fake LLM のスモーク（`benchmarks/runner.py --config configs/smoke.yaml`、費用 0）を実行する。
- (c) には GEO-Bench のローカルキャッシュが必要（README §11.4）。無い場合は ❌ になるので、先に一度オンラインで取得する。
- `experiments/` が無ければ「まだ実行なし」と表示する。既存の `experiments/<run_id>/` があれば、種類（smoke / live / pool / h1）、manifest の有無、`error` の有無、記録費用、開始時刻、`qi_geo` 診断の有無を一覧する。

### オンライン確認（`--online`・実 LLM 最小スモークを 1 回だけ・費用目安 約 $0.03）

オフライン確認で「環境・設定・機構」が ✅ になったあと、実際に API キーで 1 回だけ疎通を確かめたいときに使う。実 API を呼ぶのはこのオプションのときだけで、指定しない限りオフラインのまま。

```sh
# API キーを環境変数に export（.env はコミットしない。キーの値は表示しない）
set -a; . ./.env; set +a

# 実 LLM 最小スモークを 1 回だけ実行して manifest を確認
uv run python tools/doctor.py --online
# pytest を省いて短時間で確認する場合
uv run python tools/doctor.py --online --skip-tests
```

- 実行内容は `benchmarks/runner.py --config configs/real-smoke.yaml` と同一（1 クエリ・5 文書・`identity` + `original_geo_statistics_addition`・n=5）。出力は通常の `experiments/<run_id>/`（`manifest.json` / `results.jsonl`）に残る。`make doctor-online` でも同じ確認ができる。
- 費用目安は約 $0.03（前回実測 0.0282645 USD）。`configs/real-smoke.yaml` のトップレベル `budget_usd: 0.1` で 1 回の確認を上限 0.1 USD に頭打ちにする（累積の記録費用が上限を超えた時点で中止し、`manifest.json` に `error` と部分的な usage / 費用を残す）。所要時間は数十秒〜数分。
- 表示は `[5/5] オンライン確認` の 1 項目。`manifest.json` の `error` が空、`cost_usd` が null でなく `budget_usd` 以内なら ✅。あわせて model・run_id・`cost_usd`・所要時間・`experiments/<run_id>/` の場所と、`results.jsonl` から `identity` と `original_geo_statistics_addition` の `pawc` / `word_count_impression` / `citation_rate` の平均を表示する。
- `OPENAI_API_KEY` が無い・空の場合は実 API を呼ばずに ❌ とヒント（`set -a; . ./.env; set +a`）を出す（キーの値は表示・記録しない）。失敗・タイムアウト・費用超過も ❌ で、`error` と部分結果を表示する。
- オンラインで確かめられること: API キーの疎通、モデル名と `configs/pricing.yaml` の単価による費用計算、回答生成、引用抽出、指標計算（`pawc` / `word_count_impression` / `citation_rate`）、`manifest.json` への費用記録。オフライン確認で確かめられること（環境・設定の `--dry-run`・`experiments/` の一覧・ツールの演習）と役割を分け、まずオフライン確認を ✅ にしてから `--online` を 1 回だけ実行する。

## ② 安い順の実測メニュー

すべてリポジトリルートで実行する。実行前に `set -a; . ./.env; set +a` で API キーを export する。設定だけを検証して API を呼ばない場合は、各コマンドの `--config <path> --dry-run` を使う（`tools/doctor.py` も実行している）。

| 順 | 内容 | コマンド / 設定 | 費用目安（上限） | 所要時間の目安 | 出力先 | 何を見て判定するか |
|---|---|---|---|---|---|---|
| 1 | QI-GEO H1 パイロット（クエリなしで意図推定） | `uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1.yaml` | 約 $0.16/回（上限 1 USD、実測 0.160〜0.245 USD） | 約 2〜3 分（実測 109〜127 秒） | `experiments/<run_id>/` の `manifest.json` / `results.jsonl` / `report.md` / `optimized_document.txt` / `qi_geo/` | `report.md` のカバレッジ・妥当性・見出しベースライン比較。判定基準は protocol §9.5.1（17 本のカバレッジ 50% 以上かつ見出しベースラインより +20pt 以上、ギャップ妥当性 70% 以上）。LLM 判定は補助で、人手 2 名の判定は ③ |
| 2 | QI-GEO H2 パイロット（固定プール・5 クエリ） | `uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-qi-geo.yaml` | 約 $0.12（記録額 0.123608 USD、上限 1 USD） | 約 1 分（実測 63.5 秒） | `experiments/<run_id>/` の `manifest.json` / `results.jsonl` / `report.md` / `optimized_documents/` / `qi_geo/` | `report.md` の optimizer 別 `pawc`（`qi_geo` 対 `identity`）、スキップされたクエリ。2 クエリ程度しか評価できず結論不能になりやすい（protocol §11.7.5） |
| 3 | QI-GEO H2 本実験（固定プール・17 クエリ × 12 optimizer） | `uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-full-pool.yaml` | 約 $1.31（実測 1.307671 USD、上限 5 USD） | 約 8 分（実測 451.2 秒） | 同上 | `pawc` の `qi_geo` 対 `identity` の mean_gain・95% CI・WTR・WCP・DR、`skipped_queries`。再現性確認の 2 回目は別予算（約 $1.3、上限 5 USD、issue #27） |
| 4 | GEO-Bench 上での QI-GEO 再現（論文の主張値の追試、30 件 × 12 optimizer × n=3、主観 G-Eval は先頭 5 件） | `uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml` | 約 $5.03（pilot 0.8646135 + 本実行 4.16297625 USD、上限 15 USD/実行、`web_search` 不使用） | pilot 約 20 分（1,177 秒）・本実行 約 73 分（4,366 秒） | `experiments/<run_id>/` の `manifest.json` / `results.jsonl` / `qi_geo/` | `results.jsonl` の `pawc`・`word_count_impression`・`citation_rate` と主観 G-Eval（`subjective`）、`derived_metrics`（`qi_geo` 対 `identity`）、`manifest.json` の `cost_usd` / `error`。2026-12-21 の結果は **部分的一致・結論不能**（`docs/reproduction-protocol.md` §8） |
| 5 | L2（公開後の効果測定、関門①＋②） | protocol §8 の手順（コンテンツゲート・公開後の前後計測） | protocol §8.6 を参照（トークン単価のみの主計画 約 9.18 USD、`web_search` 追加課金込みの再試算は §6.7・§8.6、上限 15 USD は要承認） | 最短 28 日 | protocol §8 の記録先 | protocol §8.5・§8.7（クエリ単位の前後差、対照補正、中止基準） |

- GEO-Bench 再現はまず小規模確認（pilot）で手順と出力を確かめ、本実行はそのあとに 1 回だけ回す: `uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml --dry-run` → `... --limit 3` → `...`（`--limit` と `--experiments-dir` は YAML を書き換えずに上書きできる）。費用の上限はトップレベルの `budget_usd`（`configs/geobench-qi-geo.yaml` は 15 USD）で、累積の記録費用が超えた時点で中止し `manifest.json` に `error` と部分的な usage / 費用を残す。主観 G-Eval は `subjective.enabled: true` と `subjective.max_items`（既定の設定は 5）で有効になる。手順と 12 optimizer の表は `docs/reproduction-protocol.md` §8、要約は `docs/live-validation-protocol.md` §12。
- H1 の結果は LLM 判定（`results.jsonl` と `report.md`）と人手判定（③）を分けて記録する。これまでの LLM 判定は 3 回＋言い換え 1 回でいずれも不支持（README §2）。
- **保護セクションの承認済み編集を含めて H2 を測る場合**: 先に ③ のレビューで 2 名が `approve` した `experiments/<run_id>/qi_geo_review.yaml` を用意し、H2 設定（`configs/live-cbx-qi-geo.yaml` または `configs/live-cbx-full-pool.yaml` を複製）のトップレベルに `review_file: experiments/<review_run_id>/qi_geo_review.yaml` を追記してから、`uv run python benchmarks/live/pool_runner.py --config <複製した設定>` を実行する（`--dry-run` で指定を確認できる。`optimizers` に `qi_geo` と `qi_geo.diagnostics: true` が必要）。結果は `manifest.json` / `results.jsonl` の `review` と `report.md` の「承認済み編集 (review_file)」行で確認する（protocol §11.10.9）。`qi_geo_h1.py` も同じ `review_file` を受け付ける（H1 の判定値は変わらない）。
- H2 の `citation_rate` は固定プール条件で 1.0 の天井になりやすい。主指標は `pawc` と派生指標（§④）。
- H2 パイロットの 0.123608 USD は #17 以前の記録（トークン単価のみ）。`web_search` 追加課金込みの換算は protocol §11.7.4 を参照。
- 実行前に費用の見積もりと上限を確認し、上限を超える見込みなら実行しない（config の `budget_usd`）。

### 任意の URL を評価する（汎用、`benchmarks/live/page_report.py`）

CBX ページや固定クエリファイルに依存せず、任意のページ URL をそのまま渡して評価する。設定 YAML は不要で、対象サイトは URL のホストから導出する（`experiments/<run_id>/` に `page_manifest.json` / `page_results.jsonl` / `page_report.md` を書く。`.gitignore` 対象）。

```sh
# 1) ページの基本情報だけを確認（ページ取得のみ。LLM・API は呼ばない。費用 0）
uv run python benchmarks/live/page_report.py --url https://example.com/page

# 2) 生成AI検索での引用状況を測る（クエリ未指定なら QI-GEO が推定した検索意図を使う）
set -a; . ./.env; set +a
uv run python benchmarks/live/page_report.py --url https://example.com/page --live

# 3) QI-GEO の情報ギャップと追記案も出す（段階 01〜08）
uv run python benchmarks/live/page_report.py --url https://example.com/page --optimize

# 実クエリ（GSC など）を渡して比較する。見出しベースラインは --heading-baseline で明示したときだけ
uv run python benchmarks/live/page_report.py --url https://example.com/page --live \
  --queries path/to/queries.yaml --query "実際の検索語" --heading-baseline

# 設定と計画だけ表示（ネットワーク・API を呼ばない）
uv run python benchmarks/live/page_report.py --url https://example.com/page --live --dry-run

# 回答モデルに検索させるのを強制する（検索せず判定不能になるのを防ぐ。issue #36）
uv run python benchmarks/live/page_report.py --url https://example.com/page --live --force-search
# make から: make page-live URL=https://example.com/page EXTRA="--force-search"

# 推定検索意図（段階 05.5）とギャップ（段階 06〜07）の上限を既定（5 / 5）から変える（参考値。issue #53）
uv run python benchmarks/live/page_report.py --url https://example.com/page --live \
  --max-intents 8 --max-gaps 7
# make から: make page-full URL=https://example.com/page EXTRA="--max-intents 8 --max-gaps 7"
```

- 費用目安（`configs/pricing.yaml` の単価ベースの記録額、2026-12-21 時点の推定）: QI-GEO 1 回（`--optimize`、または `--live` でクエリ未指定）で約 0.1〜0.2 USD/ページ（ページ長による）、`--live` は 1 クエリあたり約 0.02 USD（CBX ベースライン実測 17 クエリで 0.346 USD 換算、`web_search` $10 / 1k calls 込み）。上限は `--budget-usd`（既定 0.5 USD）で、累積の記録費用が超えた時点で中止し、`page_manifest.json` に `error` と部分結果を残す。
- `--live` のクエリは、渡さなければ QI-GEO の段階 05.5 が文書から推定した検索意図の `query`（文書の語を使った短い検索クエリ）を使う。古い診断（`intents` 無し）は従来の上位ギャップ概念にフォールバックする。`--query` / `--queries` を渡した場合はそれが計測対象になり、QI-GEO は走らない（`--optimize` のときだけ走る）。`--queries` は YAML（`queries:` に文字列のリスト、または `{query, note}` のリスト）、1 行 1 クエリのテキスト、既存の `configs/live-cbx-queries.yaml` 形式（`target_url` は無視）を受ける。
- `--max-intents`（既定 5）/ `--max-gaps`（既定 5）: 段階 05.5 の推定検索意図と段階 06〜07 のギャップ（検出プロンプトとランキング）の上限（issue #53）。**既定は 5 / 5 のままで、既存の挙動と事前登録の評価を変えない**。既定以外の値で実行すると、dry-run の行・`page_manifest.json`（`max_intents`・`max_gaps`・`intent_truncation`）・`page_report.md`（§1 の行と「既定値以外の上限で実行」の注記。QI-GEO を実行しない `--live --query ...` では注記を出さない）に実効値が入り、事前登録の H1/H2 評価候補（上位 5 ギャップ、protocol §9.5.1）とは別の**参考値**であると明記される。差し替わるのは段階 05.5・06 のプロンプトの上限の数値だけで、構成・既定の閾値・ガードレール・`max_tokens_per_call`（1024）は変えていない（上限を増やすと応答が切れることがある）。`--max-intents` が `--max-queries` より大きいときは `--live` のクエリが `--max-queries` で頭打ちになり、変換しなかった意図の件数がレポート §3 と `intent_truncation` に出る。1 未満は引数エラー（終了コード 2）。費用は増える（意図 N 本 × `web_search` $10/1k calls = 1 クエリ $0.01 ＋ 回答ごとの LLM 費用）。
- **見出し由来のクエリは主役ではない**: 見出し（`h2`〜`h6`）と JSON-LD FAQ からのクエリは `--heading-baseline` を明示したときだけ参考のベースラインとして加わり、レポートでは「見出し由来（参考値）」と表示する。H1 の実測では見出し・FAQ 由来の候補はカバレッジが高く出やすい（QI-GEO 11.8% 対 見出しベースライン 100%、protocol §11.8）。
- 推定検索意図が実際のユーザー検索語と一致するかは未検証（H1 の LLM 判定は不支持、人手判定は評価者 1 名で実施し 7/17 = 41.2%・基準 50% 未満、protocol §11.11.7）。`--live` の引用状況は「推定意図に対するもの」と読む。レポートの「この評価で分からないこと」にも同じ注意を書いている。
- `--optimize` は保護セクションの追記案を自動採用しない（`review_required`）。要人手レビューの案は ③ の `benchmarks/live/qi_geo_review.py` で確認する。
- 単一 URL では検索順位や表示順位は測れない（引用の有無と引用元ドメインだけを見る）。回答本文・ページ本文・診断は `experiments/` にのみ保存し、コミットしない。

## ③ 人手が要るもの

保護セクション（規制・法律・薬機法・指定薬物・安全性・安全・医療・用量・用法・副作用。ブロック本文・包む見出しの階層・提案追記文・ギャップ根拠を照合し、保護時も主張保持判定 `claim_check` を記録する）の編集提案と、H1 の人手判定は自動化しない。どちらのツールも LLM 呼び出しなし・API キー不要・費用 0。

### 保護セクションのレビュー（protocol §11.10）

```sh
# 1) 診断からレビューキューを書き出す
uv run python benchmarks/live/qi_geo_review.py export --run-id <run_id>
# 2) 2 名のレビュアーが experiments/<run_id>/qi_geo_review.yaml の
#    decision / reviewer / note を記入する（decision: approve / reject / pending）
# 3) 2 名が一致して approve した追記だけを適用し候補文書を書き出す
uv run python benchmarks/live/qi_geo_review.py apply --run-id <run_id>
# 書き出しを伴わない確認
uv run python benchmarks/live/qi_geo_review.py export --run-id <run_id> --dry-run
uv run python benchmarks/live/qi_geo_review.py apply --run-id <run_id> --dry-run
```

- 同じ手順は `make review-export RUN_ID=...` と `make review-apply RUN_ID=...` でも実行できる。
- 出力: `experiments/<run_id>/qi_geo_review.yaml` と `experiments/<run_id>/cbx_candidate_<run_id>.txt`。
- `apply` は `approve` だけを適用し、ガードレール（数値・引用・URL・出典の創作禁止、grounding 必須、局所性）で拒否した件数は `guardrail_blocked` に出る。保護セクションの提案は 1 名の承認で適用しない（2 名で独立に確認し、不一致は協議して `note` に残す）。
- 候補文書はサイト側の別リポジトリのコンテンツゲートへ渡す。本番記事はこのリポジトリから編集しない。
- 承認済み編集を含めて H2 を測り直す場合は、②のメニューの説明に従って H2 設定の `review_file` に `experiments/<run_id>/qi_geo_review.yaml` を指定する。

### H1 の人手判定（protocol §11.11）

```sh
# 1) 評価者ごとに盲検シートを書き出す
uv run python benchmarks/live/qi_geo_h1_human.py export --run-id <run_id> --reviewer 1
uv run python benchmarks/live/qi_geo_h1_human.py export --run-id <run_id> --reviewer 2
# 2) 2 名に候補一覧と自分のシートだけを渡し、covered に 0 / 1 を記入してもらう
# 3) 回収した 2 名分のシートを集計する
uv run python benchmarks/live/qi_geo_h1_human.py score --run-id <run_id>
# LLM 判定（results.jsonl）との一致も併記する場合（任意）
uv run python benchmarks/live/qi_geo_h1_human.py score --run-id <run_id> \
  --llm-judgments experiments/<run_id>/results.jsonl
```

- 同じ手順は `make h1-human-export RUN_ID=... REVIEWER=1|2` と `make h1-human-score RUN_ID=...` でも実行できる。
- 出力: `experiments/<run_id>/qi_geo_h1_human_r1.csv` / `_r2.csv`、`qi_geo_h1_human_candidates.md`、`qi_geo_h1_human_score.json`、`qi_geo_h1_human_report.md`。
- シートは出所・条件名・LLM 判定・仮説を含まない盲検形式で、行の並びは固定 seed でシャッフルされる。評価者には自分のシートと候補一覧だけを渡す。
- `score` は評価者別カバレッジ、一致率、Cohen's κ、不一致項目、source 別内訳、H1 基準（§9.5.1 の 50% 以上）への当てはめ（参考値）を出す。判定基準は結果を見てから変えない。

## ④ 結果の読み方

出力先は `experiments/<run_id>/`（`.gitignore` 対象）。run の種類ごとの主なファイル:

| 見るもの | ファイル | 主なキー・内容 |
|---|---|---|
| 実行条件・費用・エラー | `experiments/<run_id>/manifest.json`（ライブ引用計測は `live_manifest.json`） | `run_id` / `started_at` / `finished_at` / `model` / `config` / `cost_usd` / `web_search_cost_usd` / `web_search_calls` / `usage_total` / `wall_time_sec` / `error`（失敗時）。H1 は `h1` / `coverage` / `validity` / `judge`、H2 は `optimizers` / `evaluated_queries` / `skipped_queries` / `pool_limits`、`review_file` 指定時は `review`（レビュー YAML のパスと SHA-256、承認・却下・未承認・ガードレール拒否の件数）、GEO-Bench 再現は `config` に含まれる `subjective`（`enabled` / `max_items`）と `budget_usd` |
| クエリ・回答ごとの記録 | `experiments/<run_id>/results.jsonl` | 1 行 1 JSON。`type` / `step` ごとのレコード。H1 は条件別カバレッジと LLM 判定、H2 は optimizer 別・クエリ別の指標とスキップ理由（`skipped` / `skip_reason`）、GEO-Bench 再現は回答ごとの `pawc` / `word_count_impression` / `citation_rate` と主観 G-Eval（step 6）、`derived_metrics`（step 7、主観は `metric: "subjective"`） |
| 人間向けサマリ | `experiments/<run_id>/report.md`（H1 人手判定は `qi_geo_h1_human_report.md`） | 条件表、optimizer 別・クエリ別の表、派生指標、スキップ一覧、注意書き |
| QI-GEO の段階 01〜08 | `experiments/<run_id>/qi_geo/<sanitized source_id>.json` | ブロック抽出、関係抽出、ギャップ、ランキング、編集試行（`status` / `reason` / `review_required` / `addition` / `grounding`） |
| 最適化後の文書 | `experiments/<run_id>/optimized_documents/<optimizer>.txt`（H1 は `optimized_document.txt`） | optimizer ごとの最適化文書 |
| 人手レビュー・人手判定 | `qi_geo_review.yaml` / `cbx_candidate_<run_id>.txt` / `qi_geo_h1_human_*` | ③ を参照 |
| 汎用ページ評価（`benchmarks/live/page_report.py`） | `experiments/<run_id>/page_manifest.json` / `page_results.jsonl` / `page_report.md` | ページの基本情報（タイトル・`h1`・本文文字数・見出し数・FAQ 数・更新日・`fetched_at`・本文 SHA-256）、QI-GEO が推定した検索意図（§2。どういう検索意図に応えるべきか、意図・検索クエリ・根拠・アンカー・信頼度）、クエリ別の引用状況（§3。対象 URL / 同一サイト / 引用シェア / 引用元ドメイン）、推定された不足（§4。何が足りないか・根拠）、追記案（§5。`--optimize` のみ、提案であり判定は任意）、費用と限界（§6） |

主要な指標の意味（定義は protocol §3、式は README §5・§14.2）:

- `citation_rate`: 回答が対象文書を引用した割合。固定プール条件では天井（1.0）になりやすい。
- `word_count_impression`: 引用量と回答内の引用位置を考慮した客観指標（paper モード、論文式 (2)）。
- `pawc`: 引用量に回答内の位置重みを掛けた客観指標（paper モード、論文式 (3)）。H2 の主指標。
- 派生指標: `mean_gain`（`identity` 比の平均改善）、`win_tie_rate`（同等以上だった割合）、`worst_case_performance`（最悪ケース）、`downside_risk`（悪化の深さ）。
- H1: カバレッジ（上位 5 ギャップが実クエリの意図を覆った割合）、見出しベースライン（既存見出し・FAQ だけの候補集合のカバレッジ）、妥当性（ギャップが文書・KG に根拠づく割合）。

## ⑤ うまくいかないとき

| 症状 | 原因と対処 |
|---|---|
| `OPENAI_API_KEY` が無い・認証エラー | ランナーは `.env` を自動読み込みしない。`set -a; . ./.env; set +a` などで環境変数に export してから実行する。キーをファイル・ドキュメント・結果に書かない。`doctor.py --online` はキーが無いと実 API を呼ばず ❌ とヒントを出す |
| 予算超過・見積もり超過で停止 | config の `budget_usd` が上限。`manifest.json` の `error` と `budget` を確認し、途中までの `results.jsonl` は残る。上限を承認なく上げない。`doctor.py --online` が費用上限で中止した場合も ❌ と部分結果が出る（`configs/real-smoke.yaml` の `budget_usd: 0.1`） |
| 主観 G-Eval のスコアが `None` になる・parse に失敗する | `benchmarks/metrics/subjective.py` の parse は `[1]` のような引用番号を無視し、最後のコロン以降の数値を採る。失敗したスコアは平均から除外される。プロンプト・評価基準は変えず、`results.jsonl` の生の応答と `max_tokens` を確認する（`docs/reproduction-protocol.md` §8.3） |
| JSON 切り詰め（`invalid_json`）や `claim_check_failed` | LLM の出力が上限内に収まらず解釈できなかった、または主張保持の判定が通らなかった。`qi_geo/<source>.json` の段階別記録と `edits.attempts` の `reason` を確認する。プロンプト・閾値・ガードレールを結果に合わせて緩めない |
| `protected_section` / `review_required` | 保護セクションに当たる提案は自動採用されない。③ の人手レビューで 2 名が `approve` したものだけを `apply` する |
| クエリがスキップされる（`no_external_citations` / `no_competitors_after_fetch`） | 前者はライブ `web_search` が外部 URL を 0 件しか引用しなかった、後者は競合ページを取得できなかった。失敗ではなく `skipped_queries` / `results.jsonl` に記録される。評価済みクエリ数を確認する |
| `doctor.py` で ❌ が出る | 出力の「次にやること」に従う。`ruff` / `pytest` / provenance（`third_party/geo_optim/LICENSE` の CRLF を壊していないか）/ ドキュメント整合を確認する。GEO-Bench が無い場合は README §11.4、NLTK は §11.3 |
| 初回実行で GEO-Bench のダウンロードに失敗する | 初回のみネットワークが必要（README §11.4）。取得後は `HF_HUB_OFFLINE=1` でオフライン利用できる |

## ⑥ やってはいけないこと

- 事前登録した判定基準・閾値・クエリセットを結果に合わせて変更しない（H1 は protocol §9.5.1、H2/H3/L2 は §9.5.2〜§9.5.3・§8）。
- QI-GEO のプロンプト・閾値・ガードレールを検証結果に合わせて緩めない。保護セクションの編集提案を自動採用しない。
- 本番記事（CBX ページ）をこのリポジトリから編集しない。本文の修正はサイト側の別リポジトリのコンテンツゲートを通す（protocol §5.1）。
- 回答本文・取得した第三者ページ本文・GSC の生値（表示回数・クリック数・表示順位）・API キー・実記事本文・診断・レビュー/盲検シートをコミットしない。`experiments/<run_id>/` にのみ保存する（README §10、protocol §5）。
- 予算上限を承認なく超えない。実行前に想定費用を確認し、`configs/pricing.yaml` の単価が最新かを確認する。
- `third_party/geo_optim/LICENSE` の CRLF を壊さない（`uv run python tools/verify_provenance.py` で確認できる）。
- オフライン確認やテストのために実 API を呼ばない（`tools/doctor.py` は既定でオフライン・費用 0・API キー不要。実 API を呼ぶのは `--online` の 1 回だけ）。
