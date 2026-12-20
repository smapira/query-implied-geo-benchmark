# 実 LLM 最小スモークの費用見積り（E19 / T6-2）

| 項目 | 値 |
|---|---|
| 対象タスク | E19（実 LLM 最小スモーク / `docs/implementation-plan.md` T6-2） |
| 対象設定 | `configs/real-smoke.yaml` |
| 単価表 | `configs/pricing.yaml` |
| 作成日 | 2026-12-20 |
| 実行状況 | **実行済み（2026-12-20）**: 実 LLM 最小スモーク成功（`run_id: 20261220T155222Z-37b30cd1`、実測 `cost_usd: 0.0282645`）。本書は実行前見積りと実測の照合を兼ねる |

本書は E19 の実行前に提示した想定費用の記録である（有料 API の事前承認ゲートは
`documents/schedule.md` §0 / `documents/plan.md` §10 のユーザー判断により撤廃済み）。
実行後の実測値は §8 に追記した。

---

## 1. モデルと単価（サンプル・要確認）

| 項目 | 値 |
|---|---|
| モデル（`configs/real-smoke.yaml` の `model`） | `gpt-5.4-mini`（実行環境のエンドポイントで利用可能なモデル名に差し替え可） |
| 実際の API 応答のモデル | `gpt-5.4-mini-2026-03-17`（日付付きスナップショットに解決） |
| プロバイダー | `openai_compatible`（`OPENAI_API_KEY`、必要なら `OPENAI_BASE_URL`） |
| プロンプト単価 | $0.75 / 1M tokens |
| コンプリーション単価 | $4.50 / 1M tokens |
| 出典・確認日 | https://developers.openai.com/api/docs/models/gpt-5.4-mini および https://developers.openai.com/api/docs/pricing（2026-12-20 UTC 確認、standard・USD） |

単価は `configs/pricing.yaml` に **サンプル / 要確認** として登録した。キャッシュ入力
（$0.075）、バッチ/Flex（50%）、Fast/Priority（2 倍）、リージョン処理（+10%）は別単価で
あり、本見積りには含めない。API 応答のモデルはスナップショット名
`gpt-5.4-mini-2026-03-17` になるため、`configs/pricing.yaml` には
`gpt-5.4-mini` と `gpt-5.4-mini-2026-03-17` の両方を同じ単価で登録している。

モデル選定の経緯: 当初のサンプル `gpt-6-luna` は、実 API で
`max_tokens` 非対応（`max_completion_tokens` を要求、HTTP 400）および
`temperature: 0.7` 非対応（既定の 1 のみ、HTTP 400）だったため採用しなかった。
`temperature: 0.7` と `max_completion_tokens` の両方に対応する `gpt-5.4-mini`
（2026-12-20 時点で現行モデル）に変更した。別モデルに差し替える場合は
`configs/pricing.yaml` の同名エントリも更新する（未登録のまま課金トークンが発生すると
`cost_usd` は `null` になる）。

---

## 2. 実データ（`test:776`）から測ったプロンプト長

`configs/real-smoke.yaml` の `dataset`（`split: test`、revision
`d60a5051227ab4b7e8f63429a3d25a574a827f9f`、`limit: 1`、`seed: 42`）は
GEO-Bench の row 776（`item_id: "test:776"`）に解決される。ローカル HF キャッシュから
読み込んだ実データの値は次のとおり（2026-12-20、nltk 3.10.4）。

| 項目 | 値 |
|---|---|
| query | 66 文字 |
| sources 数 | 5 件 |
| 各 source の `cleaned_text` 文字数 | 5,628 / 5,037 / 943 / 8,038 / 7,954（合計 27,600 文字） |
| `target_index` | 0（対象文書は 5,628 文字） |
| 回答生成プロンプト（`build_answer_prompt`） | 28,678 文字 |
| ├ `nltk.word_tokenize` 語数 | 5,146 tokens |
| └ 文字数 / 4 近似 | 7,170 tokens（28,678 / 4 = 7,169.5） |
| 最適化プロンプト（`statistics_addition`、対象文書のみ。評価クエリは含まない） | 7,087 文字 |
| 同システムプロンプト（`COMMON_SYSTEM_PROMPT`） | 687 文字 |
| ├ 合計の `nltk.word_tokenize` 語数 | 1,490 tokens（1,373 + 117） |
| └ 合計の文字数 / 4 近似 | 1,944 tokens（7,774 / 4 = 1,943.5） |

トークン数は実トークナイザの値ではない近似である。`nltk.word_tokenize` は記号も
1 token として数えるため、英語の BPE トークナイザより多め・少なめのどちらにもなり得る。
本書では nltk 語数を低めの近似、文字数 / 4 を高めの近似としてレンジを示す。実際の
トークン数は実行後の `manifest.json` の `usage_total` と `results.jsonl` の各レコード
`usage` に記録される。

実測（最終実行、`results.jsonl`）: baseline 回答プロンプト 5,535 tokens、
最適化プロンプト（システム込み）1,547 tokens、最適化後回答プロンプト 5,596 tokens。
3 つとも nltk 近似（5,146 / 1,490 / 5,146）に近く、文字数 / 4 近似より小さめだった。

---

## 3. 呼び出し回数

`benchmarks/runner.py` の実装では、1 クエリ・5 文書・
`optimizers: [identity, original_geo_statistics_addition]`・`n: 5` の実行で
LLM API リクエストは **3 回**、生成結果は **11 本**（回答 10 本 + 最適化文書 1 本）になる。

| # | パイプライン手順 | 処理 | API リクエスト数 | n | `max_tokens` | プロンプト |
|---|---|---|---|---|---|---|
| 1 | step 2 `baseline_answers` | 未最適化文書での回答生成 | 1 | 5 | 1,024 | 回答生成プロンプト 28,678 文字 |
| – | step 3 `optimized_document` | `identity`（最適化なし） | 0 | – | – | LLM 呼び出しなし |
| 2 | step 3 `optimized_document` | `original_geo_statistics_addition` | 1 | 1 | 3,192 | 手法プロンプト + システムプロンプト 7,774 文字 |
| 3 | step 4 `optimized_answers` | 最適化後文書での回答生成 | 1 | 5 | 1,024 | 回答生成プロンプト（対象文書のみ差し替え） |
| 合計 | | | **3** | | | |

補足: `benchmarks/evaluators/answer_generator.py` は回答生成 1 段につき
`chat.completions.create(..., n=5)` を **1 リクエスト**送る。OpenAI の usage は通常
リクエストあたりの `prompt_tokens` を 1 回だけ計上し、`completion_tokens` は全 choice
分を合算する。互換エンドポイントが `n=5` を 5 リクエスト相当としてプロンプトを 5 倍
課金する場合に備え、§5 に参考上限も示す。`subjective.enabled: false` のため G-Eval の
呼び出し（有効時は 175 呼び出し / クエリ）は発生しない。

ワイヤ上のトークン上限フィールドは `configs/real-smoke.yaml` の `llm.max_tokens_param: auto`
により `max_completion_tokens` で送られる（現行 OpenAI モデルは `max_tokens` を 400 で拒否する）。
`LLMClient.complete(max_tokens=...)` の引数と意味（上限トークン数）は変わらない。

---

## 4. トークン数と費用の仮定

| 仮定 | 低め | 期待値 | 高め（上限） |
|---|---|---|---|
| プロンプト近似 | `nltk.word_tokenize` | 文字数 / 4 | 文字数 / 4 |
| 回答 1 本の完了トークン | 200 | 300 | 1,024（`max_tokens` 上限） |
| 最適化文書の完了トークン | 1,063（元文書の nltk 語数相当） | 1,500 | 3,192（`max_tokens` 上限） |
| 最適化後の回答プロンプト | 元の回答プロンプトと同長と仮定 | 同左 | 最適化文書が 3,192 tokens（約 12,768 文字）まで伸びたと仮定して 8,955 tokens |

- 回答生成は 2 段（baseline / optimized）で計 10 本。最適化文書は 1 本。
- 初回実行はキャッシュヒットなし（`cache.enabled: true` だが新規キー）と仮定する。
  同一プロンプトの再実行はキャッシュヒットし、API 呼び出し・費用は 0 になる。
- リトライ（429 / 5xx / timeout に限り最大 3 回試行）は見積りに含めない。
- データセットの初回ダウンロード（約 87.6 MB）は無料だが、ネットワークと時間を使う。

最適化後の回答プロンプトの高めの値の算出:
`7,169.5 + (3,192 × 4 − 5,628) / 4 = 8,954.5 tokens`（プロンプト 28,678 文字から
対象文書 5,628 文字を最大長 12,768 文字に置換）。

---

## 5. 見積り結果

単価: プロンプト $0.75 / 1M tokens、コンプリーション $4.50 / 1M tokens（`gpt-5.4-mini` の
サンプル単価。API 応答はスナップショット `gpt-5.4-mini-2026-03-17`、同単価）。
`cost = prompt_tokens × 0.75 / 1,000,000 + completion_tokens × 4.50 / 1,000,000`。

| シナリオ | プロンプト tokens | 完了 tokens | 合計 tokens | 見積り USD |
|---|---:|---:|---:|---:|
| 低（nltk、回答 200 tokens/本、最適化文書 1,063） | 11,782 | 3,063 | 14,845 | **$0.02262** |
| 期待（文字数/4、回答 300 tokens/本、最適化文書 1,500） | 16,283 | 4,500 | 20,783 | **$0.03246** |
| 高（文字数/4、回答上限 1,024、最適化文書上限 3,192） | 18,068 | 13,432 | 31,500 | **$0.07399** |
| 参考上限（高 + プロンプトを n=5 倍課金した場合） | 82,564 | 13,432 | 95,996 | **$0.12237** |

内訳（期待シナリオ）: プロンプト 16,283 tokens = baseline 回答 7,170 +
最適化 1,944 + 最適化後回答 7,170。完了 4,500 tokens = 回答 10 本 × 300 +
最適化文書 1,500。

**結論（実行前見積り）: 想定費用は約 $0.023〜$0.122（典型的には約 $0.032）。**
為替・単価の変動を除いても 1 回の実行は 12 セント未満で、予算上のリスクは小さい。
リトライで最大 3 倍になったとしても参考上限で $0.37 程度に収まる見込み。
（実測は $0.02826 で、§8 のとおりレンジ内・低めシナリオ寄りだった。）

---

## 6. 見積りの限界と更新方法

- 単価はサンプルであり、実行環境のエンドポイント（OpenAI 公式または互換プロバイダー）が
  請求する単価と異なる可能性がある。実行前に提供元の価格ページで確認し、
  `configs/pricing.yaml` を更新する。
- 実トークン数はモデルのトークナイザと回答長に依存する。実行後は
  `experiments/<run_id>/manifest.json` の `usage_total` / `cost_usd` と
  `results.jsonl` の各 `usage` / `cost_usd` を実測値として記録する。
- モデルまたはエンドポイントを変更した場合は、`configs/real-smoke.yaml` の `model` と
  `configs/pricing.yaml` のエントリを同じキーで更新し、本書の単価と結論を再計算する。
- API がモデル名を日付付きスナップショットに解決する場合（本実行では
  `gpt-5.4-mini-2026-03-17`）、`pricing.yaml` にそのスナップショット名のキーも必要になる。
  登録漏れがあると usage は記録されるが `cost_usd` は `null` になる（警告あり）。

---

## 7. 無料の事前確認（Fake LLM、2026-12-20）

実 API を呼ばずに、`configs/real-smoke.yaml` と同じ構造（dataset・optimizers・n=5・
`experiments_dir` を一時ディレクトリに変更）で `llm.provider` のみ `fake` に差し替えて
`benchmarks.runner.run_benchmark` を実行し、次を確認した。

- パイプラインは完走し、`results.jsonl` に step 1〜8 の全レコード（19 行）が出力された。
- `manifest.json` は `model: gpt-5.4-mini`、`temperature: 0.7`、`n: 5`、`seed: 42`、
  `usage_total: 0`、`cost_usd: 0.0`、`error` なし。
- baseline / optimized の回答は各 5 本。
- 実 LLM では `llm.max_tokens_param: auto` により `max_completion_tokens` フィールドが
  送られる（`config` に `max_tokens_param: auto` が記録される）。

また、`OPENAI_API_KEY` が未設定の環境で `openai_compatible` のまま
`run_benchmark`（`experiments_dir` を一時ディレクトリに変更）を実行すると、
`MissingApiKeyError: OPENAI_API_KEY is not set` で停止し、API は呼ばれず、
`manifest.json` に `error` が記録されることを確認した。

---

## 8. 実行結果（実測、2026-12-20）

最終実行の `manifest.json`（`experiments/20261220T155222Z-37b30cd1/manifest.json`）:

| 項目 | 値 |
|---|---|
| `run_id` | `20261220T155222Z-37b30cd1` |
| `model`（設定 / API 応答） | `gpt-5.4-mini` / `gpt-5.4-mini-2026-03-17` |
| `temperature` / `n` / `seed` | `0.7` / `5` / `42` |
| `usage_total` | `prompt_tokens: 12,678`、`completion_tokens: 4,168`、`total_tokens: 16,846` |
| `cost_usd` | `0.0282645`（約 $0.0283） |
| `wall_time_sec` | `16.562` |
| `error` | なし |

処理別の実測（`results.jsonl`）:

| 処理 | API リクエスト | prompt tokens | completion tokens | cost_usd | wall_time_sec |
|---|---:|---:|---:|---:|---:|
| baseline 回答（n=5） | 1 | 5,535 | 1,245 | 0.00975 | 4.141 |
| 最適化 `original_geo_statistics_addition`（n=1） | 1 | 1,547 | 1,427 | 0.00758 | 6.853 |
| 最適化後回答（n=5） | 1 | 5,596 | 1,496 | 0.01093 | 3.882 |
| `identity` | 0 | 0 | 0 | 0.0 | 0.0 |
| **合計** | **3** | **12,678** | **4,168** | **0.02826** | **16.562** |

- 見積り（期待 $0.03246、低 $0.02262、高 $0.07399）に対し、実測は $0.02826 で
  レンジ内・低め寄り。プロンプトは nltk 近似に近く、回答完了トークンは平均約 249（baseline）／
  約 299（optimized）だった。
- 指標（`paper` モード、m=1 のため参考値）: baseline は `citation_rate: 1.0`（5/5）、
  `word_count_impression: 0.25685`、`pawc: 0.19177`。
  `original_geo_statistics_addition` 後は `citation_rate: 1.0`、
  `word_count_impression: 0.16770`、`pawc: 0.11983`。
- キャッシュ: `experiments/.cache/llm_cache.jsonl` に 3 エントリが保存された
  （`cache.enabled: true`）。

試行履歴（すべて秘密情報は含まない）:

| 実行 | モデル | 結果 | 備考 |
|---|---|---|---|
| `20261220T154646Z-5054b3fe` | `gpt-6-luna` | 失敗（HTTP 400） | `max_tokens` 非対応。`manifest.json` に `error` 記録、usage 0 / cost 0 |
| `20261220T155050Z-b446fa81` | `gpt-6-luna` | 失敗（HTTP 400） | `temperature: 0.7` 非対応。`manifest.json` に `error` 記録、usage 0 / cost 0 |
| `20261220T155139Z-847f0d1f` | `gpt-5.4-mini` | 成功（usage 12,195 / 3,059） | 応答モデル `gpt-5.4-mini-2026-03-17` の単価未登録で `cost_usd: null` |
| `20261220T155222Z-37b30cd1` | `gpt-5.4-mini` | **成功（最終記録）** | スナップショット単価を登録し、キャッシュ削除後に再実行。`cost_usd: 0.0282645` |

失敗した 2 件はクライアントの `max_tokens_param` 対応（§1 の経緯）とモデル変更の根拠として
保持している（`experiments/` は gitignore 対象）。3 件目の成功実行は実 usage を消費したが
`cost_usd` が `null` だったため、単価表を修正して最終実行をやり直した。
