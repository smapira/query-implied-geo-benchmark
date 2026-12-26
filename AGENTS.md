# AGENTS.md — このリポジトリの目的と作業記録

このファイルは、このリポジトリの**目的（ゴール）**と、これまでの**作業記録・現状・運用ルール**をまとめたものです。作業を始める前にここを読んでください。詳細はリンク先の文書が正です。

## 1. 目的（ゴール）

### GEO の目的

生成AI検索（ChatGPT・Perplexity など）の回答で、自分のコンテンツが引用され、回答の中で目立つようにすることです。従来の SEO は「検索結果で上位に表示される」ための最適化でしたが、生成AI検索ではウェブページが一覧で並ぶ代わりに、モデルが複数の情報源をまとめて1つの回答を作り、その文中にインラインで引用します。すると可視性は「順位」ではなく「回答の中で引用されるか・どれだけの分量・どの位置で引用されるか」で決まります。GEO は、コンテンツの文体・構成・内容（統計を入れる、信頼できる出典を引用する、権威ある表現にする、など）を、その引用のされ方が有利になるように書き換える手法群で、その効果を測る指標（Word Count、PAWC、主観印象）も合わせて定義しています。

### QI-GEO の目的

GEO を実際のコンテンツ制作者が使える形にすることです。既存の GEO 手法（取り込んだ9手法を含む）は、「ユーザーが実際に検索するクエリ」を前提にしています。たとえばキーワードを足す手法はクエリの語を使い、論文の実験でも評価用のクエリを与えて最適化しています。しかし現実には、コンテンツ制作者はユーザーがどんなクエリを入力するか知りませんし、同じ意図でも言い回しは無数にあります。そこで QI-GEO は、検索クエリやその派生信号を与えずに、文書そのものから「この文書はどんな検索意図に応えるべきか」を推定することを狙います。具体的には文書からエンティティと関係をグラフ化し、1ホップ広げて足りない概念＝情報ギャップを見つけ、そこを局所的に書き足します。結果として、クエリがわからなくても、また言い回しが変わっても、引用されやすい内容になることを目指す手法です。

### この基盤リポジトリの位置づけ

短く言えば、**GEO = 生成AI検索で引用されるための最適化、QI-GEO = クエリを知らずに文書から検索意図を補う GEO**。その QI-GEO を手法として検証するための評価基盤がこのリポジトリです。

```mermaid
flowchart TD
    G["ゴール: 生成AI検索で引用される状態を作る（GEO）"] --> M["手段: QI-GEO<br/>クエリを知らずに文書から検索意図を補う"]
    G --> B["既存 GEO 9 手法 / generic LLM（比較対象）"]
    M --> R["このリポジトリ = 評価基盤<br/>同一文書・同一クエリ・同一モデル・同一指標で測る"]
    B --> R
    R --> E["証拠: ベースライン・関門②固定プール・関門①+②ライブ計測"]
    E --> D["検証結果: QI-GEO が効くかの証拠"]
```

このリポジトリは **QI-GEO の検証まで**を扱い、採否の判断や別手法への切り替えは行わない（別手法に切り替える場合は別リポジトリ）。ここでの作業は、QI-GEO の仮説（H1〜H4）を測り、証拠を残すことです。

### 目的に沿った検証仮説（`README.md` §2）

- H1: 検索クエリを明示的に与えなくても、文書の意味構造から潜在的な検索意図を推定できる。
- H2: 情報ギャップを補完する局所的な文書編集によって、生成AI検索における引用率が向上する。
- H3: 検索クエリの表現が変化しても、最適化による改善効果が一定程度維持される。
- H4: 本手法は日本語および実際の Web コンテンツにも適用可能である。

## 2. 参照している論文・上流資産

| 対象 | 内容 | このリポジトリでの扱い |
|---|---|---|
| **GEO: Generative Engine Optimization**（arXiv:2311.09735、Aggarwal ほか、KDD 2024） | 生成AI検索での可視性を「引用されるか」で定義し、9 手法と GEO-Bench、指標（Word Count / PAWC / G-Eval）を提唱。最適化には対象クエリが既知 | 上流 OSS `GEO-optim/GEO`（固定コミット `c9e985f`）を `third_party/geo_optim/` に取り込み、9 手法・指標・G-Eval プロンプトを再現。比較のベースライン |
| **Query Implied Generative Engine Optimization（QI-GEO）**（arXiv:2609.27845v1、CC BY 4.0、Ramakrishna / Andreopoulos、San Jose State Univ.） | クエリなしで文書から意図を推定。共参照解決→関係抽出→KG リンク→1 ホップ拡張と coverage map→ギャップ検出→convergence ランキング→アンカーへの局所追記。主張値: 客観 +15.9%、主観 +17.6%、cited rate 0.657→0.726 | 本リポジトリの Treatment。公式コード・プロンプトは非公開（8 ページの論文のみ）のため、§IV.B〜E の記述から自前実装（`src/qigeo/optimizers/qi_geo/`）。著者・SJSU 非関与の独立実装で、出典・ライセンス・非関与は `README.md` §9・`THIRD_PARTY_NOTICES.md` |
| 関連: arXiv:2508.11158（Role-Augmented Intent-Driven GSEO） | クエリなし・意図推定系の別手法（ブログが言及） | 未再現 |
| QI-GEO 解説記事: https://blog.routeflags.com/2026/12/19/query-implied-geo/ | 上記 QI-GEO の解説 | `documents/plan.md` §2 の「本プロジェクトの研究対象」 |

## 3. 現在の状況（2026-12-21 時点）

### 3.1 目的に対してできていること

| 目的の構成要素 | 状態 | 根拠 |
|---|---|---|
| GEO（上流）9 手法・指標の再現 | 完了 | `third_party/geo_optim/`（SHA-256 一致）、`src/qigeo/optimizers/original_geo.py`、`benchmarks/metrics/objective.py` |
| 評価基盤（GEO-Bench ローダー・指標・派生指標・ランナー・manifest・費用・キャッシュ） | 完了 | `benchmarks/runner.py`、`benchmarks/metrics/`、969 passed |
| QI-GEO 本体の実装 | 完了 | `src/qigeo/optimizers/qi_geo/`（段階 01〜08・05.5 検索意図推論、追記型局所編集、ガードレール、診断） |
| 自社 CBX ページのベースライン | 完了 | 17 クエリで生成AI検索の引用 0/17（`docs/live-validation-protocol.md` §6） |
| **論文の数値の再現（GEO-Bench 上で +15.9% / +17.6% / 0.657→0.726 を確かめる）** | **実施済み（部分的一致・結論不能）** | GEO-Bench test 30 件 × 12 optimizer × n=3（run `20261221T150007Z-7c5b2dd1`、4.16297625 USD、上限 15 USD）で `qi_geo` は PAWC 0.0866→0.1067（+0.0202、+23.3%、95% CI [-0.0038, +0.0510]）、WC +0.0299、citation_rate 0.7222→0.7667（+4.44pt）、主観 G-Eval（5 件）2.9905→3.0286（+0.0381、+1.27%、95% CI [-0.2095, +0.2286]）。点推定は同方向だが CI は 0 を含み、主観 +17.6% と WTR 0.70 は再現せず。ExtendedGEOBench は非公開のため対象外（U1）。詳細は `docs/reproduction-protocol.md` §8・`docs/live-validation-protocol.md` §12 |
| 日本語・自社コンテンツでの検証（H4） | 実施（測った範囲・不支持） | 自社 CBX ページ × 実クエリ 17 本で H1/H2 を実測、追加ページ CBD で H1 評価 4/17 = 23.5%（参考値）、OpenAI `web_search` での引用は CBX・CBD とも 0/15。Perplexity・Gemini 横断は API キー・契約が無く未実施（protocol §9.5.4・§11.13.4） |
| 実サービスでの総合効果（関門①＋②、L2） | 未実施 | 記事改稿・コンテンツゲート・予算承認待ち（protocol §8） |

### 3.2 検証結果（事前登録の閾値は一貫して変更していない）

| 仮説 | 判定 | エビデンス |
|---|---|---|
| H1（クエリなしで意図推定） | **不支持**（LLM 判定 5 回＋人手 1 名） | カバレッジ 47.1% → 41.2% → 11.8%（主クエリ 3 回）、11.8%（言い換え 17 本）、**5.9%**（#38 修正後 `20261222T135035Z-64eb8a7b`）。見出しベースライン 100%、同数ベースライン 58.8% / 41.2% / 70.6%。妥当性 5/5。人手判定は評価者 1 名（オーナー）で実施し **7/17 = 41.2%**（run `20261221T174422Z-93cee898`、基準 50% 未満。2 名目・κ は行わない、protocol §11.11.7） |
| H2（局所編集で引用率向上） | **不支持**（改善の証拠なし） | 固定プール本実験（9 評価クエリ・回答 324 本）: `pawc` は `qi_geo` 0.8000 vs `identity` 0.8304（mean_gain −0.0304、WTR 0.4444、95% CI [−0.0776, +0.0197]）。#38 修正後の再測定（5 評価クエリ・回答 180 本、`20261222T135241Z-db44cc5e`）は `qi_geo` 0.8230 vs `identity` 0.8353（mean_gain −0.0123、95% CI [−0.1033, +0.1068]、WTR 0.4）で改善なし。パイロット（2 クエリ・回答 6 本）では +0.0667 だったが再現せず。`citation_rate` は固定プールで全条件 1.0 の天井 |
| H3（表現耐性） | **不支持**（2026-12-22 本格検証） | 拡張言い換え 68 本（17 意図 × 4 本）での H3a: カバレッジ **8/68（11.8%）**、見出し 68/68（差 −88.2pt）、妥当性 5/5（run `20261222T150351Z-9a5c7bb2`、0.128 USD）。H3b 固定プール（34 本 × 6 optimizer × n=3、15 評価クエリ・回答 270 本）: `pawc` `qi_geo` 0.7043 vs `identity` 0.7078、mean_gain **−0.0035（95% CI [−0.0648, +0.0658]）**、WTR 0.60（run `20261222T150832Z-fa971f4a`、1.221 USD）。H3a・H3b とも基準未達。protocol §9.5.4・§11.13 |
| H4（日本語・実サービス） | **不支持**（測った範囲） | H4(a) CBD ページ（別ページ、記事見出し・FAQ から作ったクエリ 17 本）: カバレッジ **4/17（23.5%）**、見出し 17/17、同数 5/17、妥当性 4/5（run `20261222T151637Z-5d14fd7a`、0.206 USD。CBX の事前登録基準には当てはめない参考値）。H4(b) 実 GSE（OpenAI `web_search`、`--force-search`、15 クエリ）: CBX 記事 0/15・CBD ページ 0/15 で対象 URL の引用なし（`20261222T152127Z-dfaaf934` 0.319 USD・`20261222T151852Z-ae5f289a` 0.343 USD）。Perplexity・Gemini 横断は未実施。protocol §11.13.2〜§11.13.4 |
| L2（公開後の総合効果） | 未実施 | 改稿・コンテンツゲート・予算承認待ち |
| GEO-Bench 再現（#33、論文主張の追試） | **部分的一致（結論不能）** | 30 件・n=3。`qi_geo` は PAWC +0.0202（+23.3%、95% CI [-0.0038, +0.0510]）、citation_rate +4.44pt、主観（5 件）+0.0381（+1.27%、95% CI [-0.2095, +0.2286]）、PAWC WTR 0.60。点推定は論文と同方向だが CI は 0 を含み、主観 +17.6% は再現せず。QI-GEO は 30/30 件で段階 01〜08 完走（適用 78・破棄 61 編集）。詳細は `docs/reproduction-protocol.md` §8 |

- QI-GEO の編集は本実験でも**採用 1 件（+110 文字）・破棄 4 件**（`protected_section` 2、`anchor_already_edited` 2）。CBX 記事は規制・安全性・医療の話題中心で、ガードレールが自動採用を拒否するため編集件数が小さい（ガードレールは緩めていない）。
- 費用（記録額、トークン単価＋#17 以降は `web_search` 追加課金込み）: 合計 2.562006 USD（#17 以前の `web_search` 換算 +約 0.42 USD を含めると約 2.98 USD、実請求額は未確認）。
- #33（GEO-Bench 再現）の記録費用: pilot 0.8646135 USD + 本実行 4.16297625 USD = **5.02758975 USD**（上限 15 USD/実行、`web_search` 不使用、pilot とキャッシュ共有）。

### 3.3 実装の要点

- 最適化は評価クエリを受け取らない構造（`Optimizer.optimize(document, context)`、`OptimizationContext` に `query` フィールドなし）。テストでプロンプト・引数への混入を検査。
- QI-GEO: 段階 01 文書抽出（最大 800 文字の段落ブロック）→ 02 共参照解決（mention→entity 置換）→ 03 関係抽出 → 04 KG 対応付け → 05 1 ホップ拡張＋coverage map → 05.5 検索意図推論（`intents.py`、文書由来の入力だけから意図・短い検索クエリ・根拠アンカー・信頼度・根拠を最大 `max_intents` 件）→ 06 情報ギャップ検出 → 07 convergence ランキング → 08 追記型局所編集（`{anchor_id, addition, grounding}`）。既存の段階 06〜08 のプロンプト・閾値・ガードレールと評価（H1/H2 は上位 5 ギャップ）は変えていない。
- ガードレール（既定有効、緩めない）: 数値の創作禁止、引用・URL・出典の創作禁止、局所性（他ブロックはバイト一致）、保護セクション（規制・法律・薬機法・指定薬物・安全性・安全・医療・用量・用法・副作用 → ブロック本文・包む見出しの階層・提案追記文・ギャップ根拠を照合し、自動採用せず人手レビュー）、主張保持チェック（LLM ルーブリック。保護セクションの試行でも実行して判定を診断に残す、#38）。
- 保護セクションの提案は `benchmarks/live/qi_geo_review.py` で人手レビュー（`export` → `approve`/`reject` → `apply`）。
- 2 関門モデル: 関門①（検索候補に拾われるか）と関門②（回答で引用されるか）。固定プール評価は関門②のみ、ライブ計測は関門①＋②。
- 指標: paper モード（`word_count_impression` 式(2)、`pawc` 式(3)）と legacy 上流モードの 2 系統、`citation_rate`、派生指標（Mean Gain / Win-Tie Rate / Worst-Case Performance / Downside Risk、IF-GEO 式）。
- 主観指標（G-Eval、7 観点）は `benchmarks/runner.py` で `subjective.enabled: true` により実行でき、対象文書（`target_index`）を 7 観点 × `n` 回答 × 2 条件で採点し、`subjective.max_items` で先頭 N 件に限定できる（issue #33）。`budget_usd` は累積の記録費用が上限を超えた時点で中止するガード。

### 3.4 issue の状況（smapira/query-implied-geo-benchmark）

完了・クローズ済み:
- #1〜#7: ライブ検証（CBX ページ取り込み、`web_search` クライアント、ベースライン計測、固定プール比較、L2 設計、QI-GEO 接続設計、ドキュメント整備）
- #8〜#16: QI-GEO 実装（段階 01〜08・ガードレール・診断・ランナー統合・H1 パイロット・追記型局所編集）と修正（#15 ブロック分割・出力上限、#16 編集設計）。トラッキング #14
- #17〜#22: 次期検証（`web_search` 追加課金の pricing 反映、H3 言い換えクエリ、H2 本実験、保護セクション人手レビュー、人手 H1 判定キット、最終整備）。トラッキング #23
- #26・#39: L2 公開後計測と検証サイトへの接続（not planned でクローズし再構築。候補文書が弱く #38 後も数値が改善しないため、protocol §11.12.3）
- #27: H2 固定プール本実験の独立 2 回目（実施しない。1 回目と #38 後の 2 回とも改善の証拠なし）
- #37: 計測の穴を塞ぐ（protocol §11.12.3 に計測の整理を記録。固定プールは `pawc` で見る・引用は `page_report --live --force-search` と L2 で測る・`review_file` 再計測は承認 0 件のため実施しない・H1 人手判定は 1 名の参考値・L2 はクローズ）
- #29: `web_search` 実請求額の確認と pricing 前提の確定（スコープ外として not planned でクローズ。記録額は単価による計算値・実請求額は未確認のまま。protocol §11.12.3）
- #25: 保護セクション編集提案の実レビューと候補文書作成（オーナー 1 名の判定で 3 件とも reject。候補文書は自動採用 1 件のみで作成。2 名目のレビューは行わない判断でクローズ。protocol §11.10.10）
- #24: H1 人手判定（評価者 1 名で実施・完了。covered = 1 が 7/17 = 41.2%、基準 50% 未満。2 名目・κ は行わない。protocol §11.11.7）
- #30〜#35: 恒久対応フェーズ S1〜S5（ドキュメント整合チェック、`doctor.py` と runbook、承認済み編集を計測に反映する `review_file`、GEO-Bench 上での QI-GEO 再現実験、QA と最終整備）。トラッキング #35（S1〜S5 すべて完了）
- #38: QI-GEO の弱点修正（段階 05 拡張の（概念, 出所ノード）重複判定、段階 06 複合概念の既出除外、段階 07 アンカー分散選択、段階 08 `安全` 追加・見出し階層/追記文/ギャップ根拠の照合・保護時も `claim_check` を実行して記録）。H1 再測定 `20261222T135035Z-64eb8a7b`（1/17 = 5.9%、不支持）、H2 再測定 `20261222T135241Z-db44cc5e`（5 評価クエリ、`qi_geo` 0.8230 vs `identity` 0.8353、mean_gain −0.0123、95% CI [−0.1033, +0.1068]、改善の証拠なし）。protocol §11.1.3・§11.12
- #36: `page_report --live` で回答モデルが `web_search` を呼ばず引用を測れない問題（`--force-search` を追加。`tool_choice: {"type": "web_search"}` を指定。トップページ実測 `20261222T120847Z-57c82447` で 5/5 回答が検索、対象 URL 引用 0/5、0.105 USD）
- #28: H3/H4 本格検証の設計と実施（拡張言い換え 68 本の H3a/H3b、CBD ページの H4(a)、OpenAI `web_search` での H4(b)。H3 不支持・H4 は測った範囲で不支持。protocol §9.5.4・§11.13、費用 2.216 USD）
- #53: `page_report.py` に `--max-intents` / `--max-gaps` を追加（既定 5 / 5 のまま、段階 05.5 の推定検索意図の上限と段階 06〜07 のギャップ上限を CLI から指定。dry-run・manifest・レポートに実効値と「既定値以外は参考値（事前登録の H1/H2 は上位 5 ギャップ）」の注記、`--max-intents > --max-queries` の頭打ちを `intent_truncation` に記録。テスト 17 件追加、1040 passed）。protocol §9.2・§13.3(b)、`docs/cli-guide.md`・`skills/qigeo-page-review/SKILL.md`・`docs/owner-runbook.md`・`README.md` を更新
- #45: H1 の評価候補を段階 05.5 の `intents` に切り替える（seo からの要求で決定、2026-12-22）。旧い H1 の結果（protocol §9.5.1・§11）は当時の記録として残し、新しい検証設計（#40）で `intents` を候補に新しい事前登録で測り直す。実装（`qi_geo_h1.py`・`qi_geo_h1_human.py` の候補抽出・妥当性ルーブリック・人手シート）は #40 で行う

オープン:
- #40 検証設計の再構築（クエリ・判定・編集）。オーナー判断（2026-12-22）で「検証の設計を作り直す」を採り、設計案を `docs/live-validation-protocol.md` §13 に置いた。対象文書は**固有のサイトを使わず抽象化**で決定済み（§13.3(a)）。ユーザーに実際に使ってもらいフィードバックをもらう形式を用意（§13.5、`configs/user-feedback-template.yaml`・`docs/user-feedback.md`・`benchmarks/live/user_feedback.py`）。残る決めることは §13.4（抽象文書の題材・本数、意図インベントリの作り方、判定の人手、H2 の規模、issue の切り方、ユーザー体験の対象・人数・受け渡し・使い方）
- #41 QI-GEO の手法・プロンプトの見直し（段階 05〜08 の設計）。未着手（#40 の結果を見てから着手を決める）
- #42 GEO-Bench QI-GEO 再現の追試（件数 100・反復・独立 judge）。未実施（予算・順序の判断待ち）
- #43 他サービス（Perplexity・Gemini）横断の生成AI検索引用計測。未実施（API キー・契約待ち）
- #44 L2 公開後計測の再構築。未着手（#40 の新しい検証設計の確定後）
- #46 抽象評価文書の題材と本数（protocol §13.4 の 1、オーナー判断待ち）。#40 から分割
- #47 意図インベントリ（正解データ）の作り方（protocol §13.4 の 2、オーナー判断待ち）
- #48 判定の人手を何名出すか（protocol §13.4 の 3、オーナー判断待ち）
- #49 H2 の効果測定の規模（protocol §13.4 の 4、オーナー判断待ち）
- #50 ユーザー体験の対象と人数（protocol §13.4 の 6、オーナー判断待ち）
- #51 フィードバックの受け渡しと実行環境（protocol §13.4 の 7、オーナー判断待ち）
- #52 フィードバックを新しい設計にどう使うか（protocol §13.4 の 8、オーナー判断待ち）

### 3.5 次に優先する未実施項目

1. 検証設計の再構築（#40）: オーナー判断（2026-12-22）で「QI-GEO の手法ではなく検証の設計（クエリ・判定・編集）を作り直す」を採用。対象文書は固有のサイトを使わず抽象化した文書にする（同判断）。ユーザーに実際に使ってもらいフィードバックをもらう形式を作成（§13.5、`docs/user-feedback.md`）。設計案は `docs/live-validation-protocol.md` §13（§13.2 に現行設計の制限の実測、§13.3 に作り直す設計案、§13.4 に未決のオーナー判断）
2. オーナー判断（#46〜#52、protocol §13.4 の 1・2・3・4・6〜8）: 抽象評価文書の題材・本数（#46）、意図インベントリの作り方（#47）、判定の人手（#48）、H2 の効果測定の規模（#49）、ユーザー体験の対象・人数（#50）、受け渡し・実行環境（#51）、フィードバックの使い方（#52）。決まったものから #40 の設計を確定する
3. GEO-Bench 再現の追試（#42）: 件数・反復・主観サンプルを増やす追試（`limit: 30` → 100、複数回実行、独立 judge）。30 件・主観 5 件・1 回実行の結果は CI が 0 を含み結論不能のまま
4. QI-GEO の手法・プロンプトの見直し（#41）: #40 の結果を見てから着手を決める（段階 05〜08 の設計）
5. 他サービス横断の引用計測（#43）: Perplexity・Gemini は API キー・有料契約待ち
6. L2 公開後計測の再構築（#44）: #40 の新しい検証設計の確定後に再開

## 4. 主要ドキュメント

- `README.md` — セットアップ・実行方法・構成・原論文との差異
- `documents/plan.md` — Phase 0〜6 の計画書（ミッション・DoD）
- `documents/schedule.md` — 直列タスク計画（E1〜E21、QI-GEO Q1〜Q6・Q4.5・Q4.6、次期検証 R1〜R6、恒久対応 S1〜S5）
- `docs/live-validation-protocol.md` — ライブ検証プロトコル 第 7 版（§1〜§10 設計と結果、§9.5.4 H3/H4 の事前登録、§11 実装・検証記録、§11.10 保護セクションのレビュー、§11.11 人手 H1 判定、§12 GEO-Bench QI-GEO 再現、§13 検証設計の再構築）
- `docs/user-feedback.md` — ユーザーフィードバックの手順と形式（#40・protocol §13.5。`configs/user-feedback-template.yaml`・`configs/user-feedback-example.yaml`・`benchmarks/live/user_feedback.py`）
- `skills/qigeo-page-review/SKILL.md` — ユーザーの AI エージェント向けの配布用スキル（ページ評価の実行・説明・フィードバックの記入と検査）。使い方は `skills/README.md`
- `docs/owner-runbook.md` — オーナー向けの 1 枚手引き（オフライン確認、費用の安い順の実測メニュー、任意 URL の汎用ページ評価 `benchmarks/live/page_report.py`、人手レビュー/H1 人手判定、結果の読み方、トラブル対処）
- `docs/cli-guide.md` — CLI ガイド（各コマンドの入力・出力・保存先・費用・終了コードの一覧）
- `documents/qi-geo-checklist.md` — QI-GEO 実装（#8〜#16）・次期検証（#17〜#22）・恒久対応（#30〜#35）の完了確認・費用・混入チェック
- `documents/live-validation-checklist.md` — ライブ検証（#1〜#7）の完了確認
- `docs/reproduction-protocol.md` — 固定プール GEO-Bench の再現手順・実測記録
- `docs/dod-checklist.md` — Definition of Done の判定と根拠
- `docs/upstream-integration.md`、`docs/adr/0001-upstream-integration.md`、`THIRD_PARTY_NOTICES.md`、`third_party/geo_optim/UPSTREAM.md` — 上流取り込みとライセンス

## 5. よく使うコマンド

```sh
# 主なコマンドのショートカット（Makefile。API を使う target は .env の OPENAI_API_KEY だけを読む）
make help
make verify
make page-full URL=https://example.com/page

# 検証（6 コマンド。すべて成功させる）
uv run ruff check .
uv run ruff format --check .
uv run pytest -q                    # 969 passed（2026-12-21 時点、ネットワーク不要）
uv run python tools/verify_provenance.py
uv run python tools/check_docs_consistency.py   # ドキュメント整合（リンク・パス・節参照・issue 一覧）
uv run python tools/doctor.py  # 環境診断（doctor）（オフライン・費用 0・API キー不要。手引きは docs/owner-runbook.md）

# doctor のオプション
uv run python tools/doctor.py --skip-tests   # pytest を省く
uv run python tools/doctor.py --json         # 機械可読出力
uv run python tools/doctor.py --online       # 実 LLM 最小スモーク 1 回のみ（要 OPENAI_API_KEY、費用目安 約 $0.03、上限 budget_usd 0.1 USD。--skip-tests 併用可）

# Fake LLM・費用 0 のスモーク
uv run python benchmarks/runner.py --config configs/smoke.yaml

# 実 LLM（API キーは環境変数で渡す。.env はコミットしない）
set -a; . ./.env; set +a
uv run python benchmarks/live/runner.py --config configs/live-cbx.yaml              # ライブ引用計測（ベースライン）
uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-full-pool.yaml   # 固定プール H2 本実験（上限 5 USD）
uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1.yaml     # H1 パイロット
uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbx-qi-geo-h1-expanded.yaml          # H3 本格検証: 拡張言い換え 68 本での H1 評価（上限 2 USD。実行済み）
uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-paraphrases-expanded-h2.yaml   # H3 本格検証: 34 本 × 6 optimizer の固定プール（上限 6 USD。実行済み）
uv run python benchmarks/live/qi_geo_h1.py --config configs/live-cbd-qi-geo-h1.yaml                    # H4(a): CBD ページの H1 評価（クエリ 17 本、上限 2 USD。実行済み）
uv run python benchmarks/live/qi_geo_review.py export --run-id <run_id>             # 保護セクションのレビューキュー
uv run python benchmarks/live/qi_geo_h1_human.py export --run-id <run_id> --reviewer 1 # 人手 H1 判定シート
uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml --dry-run   # GEO-Bench QI-GEO 再現の設定検証
uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml --limit 3   # 小規模確認（pilot。記録 0.8646135 USD）
uv run python benchmarks/runner.py --config configs/geobench-qi-geo.yaml            # 同 本実行（30 件、上限 15 USD。記録 4.16297625 USD）

# 任意の URL の汎用ページ評価（設定 YAML 不要。対象サイトは URL のホストから導出）
uv run python benchmarks/live/page_report.py --url https://example.com/page            # ページ基本情報のみ（ページ取得のみ、API 不要）
uv run python benchmarks/live/page_report.py --url https://example.com/page --live     # 引用状況（クエリ未指定なら QI-GEO 推定検索意図。費用目安 0.1〜0.2 USD + クエリ数）
uv run python benchmarks/live/page_report.py --url https://example.com/page --optimize # QI-GEO のギャップと追記案（段階 01〜08）
uv run python benchmarks/live/page_report.py --url https://example.com/page --live --query "実際の検索語" --heading-baseline  # 利用者クエリ + 見出しベースライン（参考値）
uv run python benchmarks/live/page_report.py --url https://example.com/page --live --dry-run  # 設定と計画の表示（ネットワーク・API なし）

# ユーザーフィードバック（#40・protocol §13.5。費用 0・API 不要）
uv run python benchmarks/live/user_feedback.py validate experiments/user_feedback/<feedback_id>.yaml
uv run python benchmarks/live/user_feedback.py summarize experiments/user_feedback/*.yaml --output experiments/user_feedback/summary.md
```

## 6. 運用ルール・制約（必ず守る）

- **作業を始める前・設計を変える前に `.agents/skills/qigeo-goal/SKILL.md` を読む**（QI-GEO のゴールを見失わないためのチェックリスト。H1/H2 など結果が否定的なときに、推定ではなく利用者提供クエリや見出し由来クエリを主役にしてしまう罠を防ぐ）。
- **コミットしないもの**: API キー等の秘密情報（`.env`）、`experiments/`（生データ・診断・最適化文書・レビュー/盲検シート・キャッシュ）、`.cassettes/`、GSC の生値（表示回数・クリック数・表示順位・取得 JSON）、顧客情報、取得した第三者ページ本文、生成AI検索の回答本文、GEO-Bench のデータ内容（CC BY-SA 4.0）。これらは `experiments/<run_id>/` にのみ保存する。`.gitignore` 済み。
- **ユーザーフィードバック**: `docs/user-feedback.md` の形式（schema version 1）で記入し、`experiments/user_feedback/` に置く（コミットしない）。氏名・連絡先・公開したくない URL・ページ本文・回答本文はシートに書かない。集計は `benchmarks/live/user_feedback.py summarize`（費用 0）。探索的な材料であり、事前登録された検証の代わりにしない（protocol §13.5）。
- **本番記事はこのリポジトリから編集しない**。CBX ページの改稿は別リポジトリ・サイト側のコンテンツゲートを通す（protocol §5.1）。
- **評価用クエリを最適化に渡さない**（データリーク防止）。テストで固定している。
- **事前登録の判定基準・閾値・クエリセットを結果に合わせて変更しない**（H1: カバレッジ ≥50% かつ見出し比 +20pt、妥当性 ≥70%）。
- **QI-GEO のプロンプト・閾値・ガードレールを検証結果に合わせて緩めない**。保護セクションの自動採用は行わず人手レビュー（protocol §9.6・§11.10）。
- **実 API の予算上限**: 実行前に見積りを確認し、上限を超える見込みなら実行しない（H1 1 USD、H2 本実験 5 USD、H3 の H1 評価 2 USD、H3 の固定プール 6 USD、H4(a) の CBD ページ 2 USD、`page_report --live` 0.5 USD/実行、L2 15 USD など）。`configs/pricing.yaml` の単価は要確認（`web_search` は $10/1k calls を前提値として採用）。
- **ライセンス**: リポジトリ本体は GPL-3.0-or-later（`LICENSE`）。`third_party/geo_optim/` は上流どおり Apache-2.0（`third_party/geo_optim/LICENSE`、CRLF 維持、SHA-256 `1eb85fc9…`）。`third_party/` の改行を壊さない。QI-GEO 論文（arXiv:2609.27845v1）は CC BY 4.0。本リポジトリの QI-GEO 実装は著者・SJSU 非関与の独立実装（出典・ライセンスは `README.md` §9・`THIRD_PARTY_NOTICES.md`）。
- **テストはネットワーク不要**（Fake LLM・合成データ・socket 遮断）。実記事本文・第三者本文をテストに使わない。
- **ドキュメントを更新したら `uv run python tools/check_docs_consistency.py` を実行する**（違反 0 件をコミットの条件にする）。`AGENTS.md`・`README.md`・`documents/*.md`・`docs/**/*.md` の相対リンク、バッククォートのリポジトリパス、`docs/live-validation-protocol.md` の節参照、`AGENTS.md` §3.4・§3.5 と `documents/schedule.md` §2.2・§2.3 の issue 一覧（S 表の完了/未完了の行ごと）を検査する。
- **ドキュメントは日本語**。実測値を記録し、不支持・結論不能も正直に書く。
- リポジトリは GitHub 上 PUBLIC。`documents/plan.md` は変更しない（Phase 5 時点のスコープ記述として保持し、変更は protocol / checklist に記録）。
- 役割分担: worker サブスレッドが実装（隔離 worktree）、親がレビュー・テスト・実測値の確認・コミット・push・issue クローズを行う。

## 7. 作業記録（時系列）

| フェーズ | 内容 | 結果・記録 |
|---|---|---|
| Phase 0〜6（E1〜E21、コミット `647db06`〜） | 上流 GEO の取り込み（vendored、9 手法・指標・G-Eval プロンプト）、評価基盤、QI-GEO スタブ、実 LLM スモーク、再現性検証、README/DoD | DoD 15 項目達成。実 LLM スモーク 1 クエリ 5 文書で $0.028、再現性: Fake 完全一致・実 LLM は非決定的。QI-GEO 本体は Phase 5 ではスコープ外 |
| ライセンス（`99e7c11`） | GPL-3.0-or-later を追加、README §10 を「ライセンス・機密性」に更新 | `third_party/geo_optim` は Apache-2.0 のまま |
| ライブ検証（#1〜#7、`2a4d8b1`〜`bad0d6b`） | 自社 CBX ページ（20,181 文字）とクエリ 17 本（GSC 14 + 記事 3）、`web_search` クライアント、ライブ計測ランナー、固定プール比較、L2 設計、QI-GEO 接続設計 | ベースライン: 対象ページ引用 0/17、サイト引用 0/17（費用 0.116 USD、トークン単価のみ）。固定プール 5 クエリ中 2 評価（`identity` 0.8972 が最大、結論不能）。波及: 記事抽出の User-Agent 差、URL 正規化の共通化、引用係数の整理 |
| QI-GEO 実装（#8〜#16、`3cd8c55`〜`5ca0d82`） | 段階 01〜08、`QiGeoConfig`、ガードレール、診断、ランナー統合（`qi_geo:` 設定）、H1 パイロット。修正 #15（単一行記事の文境界分割・出力トークン上限）、#16（追記型局所編集・段階 03 スキーマ簡潔化） | H1: 3 回とも不支持（47.1% → 41.2% → 11.8%）。#16 で採用編集 1 件（+98 文字）。論文 §IV.E に合わせて編集を置換型→追記型に変更 |
| 次期検証（#17〜#22、`117264c`〜`19ec696`） | `web_search` 追加課金（$10/1k calls）を pricing と費用計算に反映、H3 言い換え 17 本での H1 評価、固定プール本実験、保護セクションの人手レビュー（`qi_geo_review.py`）、人手 H1 判定キット（`qi_geo_h1_human.py`）、ドキュメント最終化 | H3 言い換え: 11.8%（不支持）。H2 本実験（9 評価クエリ・回答 324 本、費用 1.308 USD）: `pawc` `identity` 0.8304 / `qi_geo` 0.8000 / `generic_llm` 0.7387、`qi_geo` mean_gain −0.0304、95% CI [−0.0776, +0.0197] → **改善の証拠なし（不支持）**。波及: `article.py` の `RecursionError` 修正、`append_addition` の改行位置修正 |
| GEO-Bench 再現（#33、`20261221T150007Z-7c5b2dd1`） | GEO-Bench test 30 件 × 12 optimizer × n=3、主観 G-Eval は先頭 5 件。`configs/geobench-qi-geo.yaml`、`benchmarks/runner.py` の G-Eval 有効化・`subjective.max_items`・`budget_usd`・`--limit`、`benchmarks/metrics/subjective.py` の parse 修正 | pilot `20261221T144021Z-a208da72`（limit 3、0.8646135 USD）→本実行 4.16297625 USD（合計 5.02758975 USD）。`qi_geo` PAWC +0.0202（+23.3%、95% CI [-0.0038, +0.0510]）、WC +0.0299、citation_rate +4.44pt、主観（5 件）+0.0381（+1.27%）、PAWC WTR 0.60。点推定は同方向だが CI は 0 を含み、主観 +17.6% は再現せず（部分的一致・結論不能）。G-Eval の parse は pilot で `[1]` 誤認と max_tokens 切れを修正 |
| 恒久対応フェーズ S1〜S4（#30〜#33、`83f1396`〜`bf86c49`） | S1 `tools/check_docs_consistency.py`（リンク・パス・節参照・issue 一覧）、S2 `tools/doctor.py` と `docs/owner-runbook.md`、S3 `review_file`（承認済み編集を H2/H1 計測に反映、`apply_approved_edits`）、S4 は上表の GEO-Bench 再現 | テスト 817 → 908 passed、`doctor` 22 項目すべて ✅。チェッカーの S 表ルールは完了/未完了の行ごとに §3.4 の完了/オープン一覧と突き合わせる形に更新（#33 クローズで不整合を検出したため） |
| 恒久対応フェーズ S5（#34、QA と最終整備） | 6 コマンドの完走、混入チェック、各文書の最終化（`docs/owner-runbook.md` に GEO-Bench 再現・`budget_usd`・`--limit`、`documents/qi-geo-checklist.md` に S フェーズの節と費用合計 7.58959575 USD、`documents/schedule.md` S5 完了、`README.md` §2・§12.5・§13、本書 §3.4・§3.5・§5・§7）。チェックルール・プロンプト・ガードレール・閾値は変更なし | 6 コマンドすべて成功（`pytest -q` 910 passed（unit 893 + integration 17）、`ruff format --check .` 105 files、`check_docs_consistency` 15 documents・0 violations、`doctor` ✅ 22 / ❌ 0 / ⏭ 0）、混入チェック 163 ファイルで 0 件。テスト追加なし（908 → 910 passed は bf86c49 のチェッカーのルール更新で追加した 2 件） |
| オンライン確認の追加（`doctor.py --online`） | `tools/doctor.py` に `--online`（既定はオフラインのまま。`OPENAI_API_KEY` があれば `configs/real-smoke.yaml` の実 LLM 最小スモークを 1 回、`budget_usd: 0.1` で実行し `[5/5] オンライン確認` を追加）。`docs/owner-runbook.md` §①・§⑤、`README.md` §11.5、テスト 9 件追加 | 実キーでの確認 2 回（worker 隔離 worktree `20261221T165611Z-02b67ad7` 0.028769 USD、この worktree `20261221T165942Z-9b3eae98` 0.029298 USD・18.5 秒、ともに ✅）。6 コマンド成功、`pytest -q` **919 passed**、追跡 163 ファイル |
| 任意 URL の汎用ページ評価 CLI（`benchmarks/live/page_report.py`） | 設定 YAML 不要の CLI。ページ基本情報（`fetch_article`）→ QI-GEO（`--optimize` は段階 01〜08、`--live` でクエリ未指定なら段階 01〜07 で推定検索意図を導出）→ `--live` は `web_search` で引用を集計。クエリは「QI-GEO 推定検索意図（既定）/ 利用者指定（`--query`・`--queries`）/ 見出し由来（`--heading-baseline` を明示したときだけ、参考値）」。共通化: `benchmarks/live/citations.py`（引用レコードと集計の単一定義）、`_common.py` に `create_web_search_client`・`BudgetGuardLLMClient`（予算超過後はプロバイダを呼ばない）・`web_search_cost_for_tracker`。`docs/owner-runbook.md` §②・§④、`README.md` §12.5・§13、`AGENTS.md` §4・§5、`tests/unit/test_page_report.py` 46 件、ルートの `Makefile`（`make help` / `verify` / `doctor(-online)` / `page(-dry|-live|-full) URL=...` / `h1` / `h2(-full)` / `geobench(-dry|-pilot)` / `review-export` / `review-apply` / `h1-human-export`） | 実 URL の無料経路（ページ取得のみ・費用 0）は `20261221T172450Z-73db8687`（記事ページ）と `20261221T173748Z-1146cb3b`（サイトのトップページ）で確認。トップページで `0 chars < 1000` になったのを受け、`fetch_article` の本文選択を「最小文字数に届く候補（`<article>`→`<main>`→`<body>`）を選び、届かなければ最長」に修正（空の `<main>` を飛ばす）し、短すぎるエラーに想定原因を追加。実 API 実行（記事ページ、`--live --optimize`）: `20261221T174422Z-93cee898`、費用 0.1323915 USD、69.5 秒。QI-GEO 推定検索意図 5 件（`CBXの毒性試験`・`CBXの臨床試験` など）で生成AI検索の引用は 0/5（同一サイト 0/5、引用元は PubMed・ClinicalTrials.gov）、編集は試行 5・採用 1（生合成経路）・破棄 4（`protected_section`）。トップページ `https://www.thch-vape.shop` でも実行（`20261221T175119Z-dfe1fa9e`、0.047211 USD、38.2 秒、推定検索意図 5 件は配送・返品・支払い・成分・安全性）。この実行で `web_search` を呼ばなかった回答が 5 件とも 0 回だったため、レポートを修正し「web_search を実行した回答」を表示、引用率の分母を web_search を実行した回答に限定、未実行があれば注記するようにした（`web_search_calls` が 0 の回答は引用の有無を判定できない）。オフラインで `pytest -q` **969 passed**（108 files）、`ruff check .` / `check_docs_consistency.py` 0 violations。推定検索意図はギャップ概念をそのままクエリにする（新しいプロンプトなし）。妥当性は未検証（H1 不支持・人手判定 #24 未実施）とレポートに明記 |
| QI-GEO 論文の帰属表示（2026-12-22） | 原論文（arXiv:2609.27845v1、CC BY 4.0）の一次資料を確認し、`README.md` §9 に書誌・ライセンス・独立実装・著者/SJSU 非関与・ETD 1755 未参照を追記、§10 にライセンス注記、`THIRD_PARTY_NOTICES.md` に QI-GEO 論文セクション、`AGENTS.md` §2・§6 のライセンス記述を更新（コード・プロンプト・ガードレール・閾値は不変） | 6 コマンド成功（`pytest -q` 967 passed、`check_docs_consistency` 15 documents・0 violations、`doctor` ✅ 22 / ❌ 0 / ⏭ 0） |
| CLI ガイドと doctor 改名（2026-12-22） | `docs/cli-guide.md`（全コマンドの入力・出力・保存先・費用・終了コード）、旧 owner_check → `tools/doctor.py`（`make doctor` / `make doctor-online`）、`Makefile`（`make help` 等） | `check_docs_consistency.py` 16 documents・0 violations、`pytest -q` 969 passed、`doctor` ✅ 22（オフライン） |

| `web_search` 未実行の修正（#36、2026-12-22） | `OpenAIWebSearchClient(force_search=True)` で Responses API の `tool_choice: {"type": "web_search"}` を指定し、`page_report.py --live --force-search` で検索を強制できるようにした（既定は従来どおりモデルの判断。CBX ベースラインの記録値は変えない）。`flags.force_search` を manifest に記録し、レポート §3 に注記。`docs/cli-guide.md` §8・`docs/owner-runbook.md` §②・`README.md` §12.5。テスト 3 件追加（`force_search` の `tool_choice`、`--force-search` の `--live` 必須・dry-run・クライアント引数・manifest・レポート）。page_report の `flags` に `force_search` が加わったための既存テスト更新 1 件 | トップページで実 API 確認 `20261222T120847Z-57c82447`: 5/5 回答が web_search を実行（5 呼び出し、`source=response`）、対象 URL・同一サイト引用 0/5、引用シェア 0.0000、41.98 秒、記録 0.10524575 USD（うち web_search 0.05、上限 0.5）。`pytest -q` 972 passed、`check_docs_consistency` 16 documents・0 violations、`doctor` 22 項目 ✅（オフライン）。AGENTS §3.4 に継続タスク #37〜#39 と `documents/schedule.md` §2.3 の S6〜S8 を追加 |

| 保護セクション提案の実レビュー（#25 の一部、2026-12-22） | run `20261221T174422Z-93cee898`（CBX ガイド記事）の保護セクション提案 3 件をオーナー 1 名が判定し、3 件とも `reject`（記事の既出内容の言い換え 2 件、記事に無い主張 1 件）。`qi_geo_review.py apply` で候補文書 `cbx_candidate_20261221T174422Z-93cee898.txt`（20,235 文字、自動採用 1 件 +54 文字）を生成。弱点（`claim_check: not_run`・ギャップが既出内容に立つ）は #38 に記録。protocol §11.10.10 | 保護セクション提案の適用 0 件。判定理由は `experiments/` の `qi_geo_review.yaml`（非コミット）。$0 |

| `page_report` のレポートを 3 層に分離（2026-12-22） | `page_report.md` を 6 節に再構成: §2 推定検索意図（概念・アンカー・信頼度）、§4 推定された不足（何が足りないか・根拠・支持エンティティ）、§5 追記案（`--optimize` のみ。提案であり判定は任意と明記）、§6 費用と限界。`page_report.py` の `_optimization_section` を `_gaps_section` と `_proposals_section` に分割。`docs/cli-guide.md` §8・`docs/owner-runbook.md` §④ を更新。既存 3 run の `page_report.md` を再生成 | `pytest -q` 972 passed、`check_docs_consistency` 16 documents・0 violations、`ruff` OK。追記案だけを出して判断を求めていた (#25 のやりとり) のを、意図 → 不足 → 追記案の順に見せる形に修正 |

| H1 人手判定（#24、2026-12-22） | 盲検シート（17 本、固定 seed のシャッフル）と上位 5 ギャップの候補一覧（run `20261221T174422Z-93cee898`）を用意し、評価者 1 名（オーナー）が `covered` を記入。**2 名目は行わない判断**のため `score`（κ）は実行しない。protocol §11.11.7、§11.5、README §2 | covered = 1 が **7/17 = 41.2%**（#4 に 2 件、#5 に 5 件、#1〜#3 に 0 件）。事前登録の基準 50% 以上は下回る（1 名分の参考値）。費用 $0 |

| スコープの確認（2026-12-22、オーナー判断） | 扱う範囲を「検索意図の推定＋局所追記の提案」の両方（案 A、論文どおり）に確定（推定だけの案 B は採らない）。出力は 3 層（推定検索意図 → 推定された不足 → 追記案）を維持し、追記案は提案（判定は任意）。protocol §9.1、`page_report.md` §2・§4・§5 | コード・プロンプト・閾値の変更なし（ドキュメントのみ） |

| QI-GEO の弱点修正（#38、2026-12-22、実装とテストのみ） | 段階 05: 展開の重複を（概念, 出所ノード）で判定し、別エンティティ由来の展開を残す（`expansion.py`）。段階 06: 複合概念を部分に分けて既出判定し、既出の部分だけで作られたギャップを除外（`gaps.py`）。段階 07: 選択をアンカー単位で分散し、残枠は次ランクで埋める（`ranking.py`）。段階 08: 保護セクション判定に `安全`・包む見出しの階層・提案追記文・ギャップ根拠を追加し、保護時の試行でも主張保持チェックを実行して `passed` / `failed` / `error` を記録（`guardrails.py`・`edits.py`）。レビューキューに `claim_check` を表示（`benchmarks/live/qi_geo_review.py`）。protocol §9.6・§11.1.3 | プロンプト・閾値・`max_gaps`・`max_expansion_terms` は不変。記録済み診断での確認（$0）: CBX ガイド記事 `20261221T174422Z-93cee898` は複合概念 2 件が段階 06 で除外、トップページ `20261221T181753Z-e6cb95c7` の「安全基準の具体内容」（b0001）と `20261221T175119Z-dfe1fa9e` の「各成分の違いの説明」（b0001）が保護に回る。**H1/H2 の再測定は未実施（親スレッドで実施）** |

| QI-GEO の弱点修正の再測定（#38、2026-12-22） | worker（隔離 worktree）の実装をレビューし `e1edeea` でコミット。H1 再測定 `20261222T135035Z-64eb8a7b`（0.166 USD）: 1/17 = 5.9%、不支持、編集 5 試行・自動採用 0・保護 4 件（`claim_check` 2 failed）。H2 再測定 `20261222T135241Z-db44cc5e`（0.901 USD）: 5 評価クエリ、`qi_geo` 0.8230 vs `identity` 0.8353、mean_gain −0.0123（CI [−0.1033, +0.1068]）、改善の証拠なし。protocol §11.12 | `pytest -q` 981 passed、`check_docs_consistency` 0 violations、費用計 1.067 USD（累計 約 9.05 USD） |

| 計測の整理（#37、2026-12-22） | 固定プールは `citation_rate` 1.0 の天井なので H2 は `pawc` と派生指標で見る／引用は `page_report --live --force-search` と L2 で測る（`web_search_calls > 0` の回答だけを分母に）／`review_file` の承認済み編集再計測は #25 で承認 0 件のため実施しない／H1 人手判定は 1 名の参考値（41.2%）／L2（#26・#39）はクローズし再構築、#27 は実施しない。protocol §11.12.3、`documents/schedule.md` S6 完了・S8 クローズ | コード変更なし（ドキュメントのみ）。`check_docs_consistency` 0 violations、`pytest -q` 981 passed |

| 保護セクションのレビューを 1 名でクローズ（#25、2026-12-22） | 残っていた 2 名目のレビューは行わない判断（3 件とも reject で適用する提案が無いため）。protocol §11.10.10 の記録を「1 名の判定で完了」とし、#25 をクローズ | コード・文書の実質変更なし（§11.10.10 の残タスク欄のみ更新）。費用 $0 |

| ユーザーの AI エージェント向けスキルを作成（#40、2026-12-22） | `skills/qigeo-page-review/SKILL.md`（Agent Skills 形式。ユーザーの許可確認・API キー・費用の同意・代筆禁止・シート記入・`validate`/`summarize`・限界の説明を手順化）、`skills/README.md`（スキルの渡し方・依頼テンプレート）。`docs/user-feedback.md` に「AI エージェントに任せる場合」、`AGENTS.md` §4、`README.md` §13 | 費用 0 USD・API 呼び出しなし。`check_docs_consistency` 17 documents・0 violations |
| ユーザーフィードバックの形式を作成（#40、2026-12-22） | オーナー判断「ユーザー側に実際に使ってもらいフィードバックをもらう形にする」を採り、フィードバックの形式と道具を作成: `configs/user-feedback-template.yaml`（記入シート、schema version 1）、`configs/user-feedback-example.yaml`（架空のサンプルページの記入例）、`docs/user-feedback.md`（手順・項目・選択肢・記入ルール・集計の読み方）、`benchmarks/live/user_feedback.py`（`validate` / `summarize`、LLM なし・費用 0）、`tests/unit/test_user_feedback.py` 15 件。記録は 3 層（§2 推定検索意図・§4 不足・§5 追記案）の項目別判定 + `missed_intents` / `actual_queries` + `overall`。protocol §13.5、§13.4 に 6〜8（対象・人数、受け渡し、使い方）を追加。`docs/cli-guide.md` §11、`AGENTS.md` §3.4/§3.5/§4/§5/§6 | 費用 0 USD・API 呼び出しなし。`pytest -q` 1002 passed、`check_docs_consistency` 17 documents・0 violations |
| 対象文書の抽象化の決定（#40、2026-12-22） | オーナー判断「このツールは公開しているので、固有のサイトなどは使わず抽象化する」を採り、`docs/live-validation-protocol.md` §13.3(a) を抽象化・合成の評価文書に書き換えた（実在のサイト・商品名・GSC の実クエリを使わない。CBX・CBD の既存データは当時の記録として残し、新設計には使わない）。§13.3(c) の実 GSE は抽象文書では測らない（公開ページを持つ場合の任意の追加として #43・#44 に分離）。§13.4 の 1 は決定済みにし、残る判断を「抽象文書の題材・本数」に更新 | 費用 0 USD、API 呼び出しなし。`check_docs_consistency` 0 violations |
| 未実施項目の issue 化（#41〜#44、2026-12-22） | 「未実施のまま残しているもの（issue なし）」のうち未着手・実施待ちの 4 件を起票: #41 QI-GEO の手法・プロンプトの見直し（段階 05〜08、#40 の結果を見てから）、#42 GEO-Bench QI-GEO 再現の追試（件数 100・反復・独立 judge、費用目安 約 14 USD〜）、#43 他サービス（Perplexity・Gemini）横断の引用計測（API キー・契約待ち）、#44 L2 公開後計測の再構築（#40 の設計確定後）。`AGENTS.md` §3.4・§3.5・`documents/schedule.md` §2.3（S10〜S13 を未完了で追加） | コード変更なし・費用 0 USD。`check_docs_consistency` 0 violations。行わない判断/スコープ外の項目（H1 2 名目・保護セクション 2 名目・H2 独立 2 回目・実請求額確認）は issue にしない |
| 検証設計の再構築の決定（#40、2026-12-22） | オーナー判断で「検証の設計（クエリ・判定・編集）を作り直す」を採用（QI-GEO の手法・プロンプトは変えない）。`docs/live-validation-protocol.md` §13 に設計案を追記: §13.2 に現行設計の制限（候補数の非対称・n=17 の Wilson CI・編集採用 9/40 = 22.5% と H3b の MDE 0.096・実 GSE 0/15 の CI 上限 21.8%・記事由来の正解データ）、§13.3 に作り直す設計の案（見出しを見ない意図インベントリ n≥50、凍結した QI-GEO 出力への複数判定と κ、同数ベースラインと recall@k、差の CI による判定、編集は供給と効果を分離して承認済み編集を主アームに、実 GSE はスクリーニング→本計測）、§13.4 に未決のオーナー判断。issue #40 を起票。新規 API 呼び出しなし | 費用 0 USD。`pytest -q` 987 passed、`check_docs_consistency` 0 violations。既存の事前登録・結果（§11）は変更なし |
| H3/H4 本格検証の実行（#28、2026-12-22） | H3a `20261222T150351Z-9a5c7bb2`（68 本、0.128 USD）: 8/68 = 11.8%、見出し 100%、妥当性 5/5 → 不支持。H3b `20261222T150832Z-fa971f4a`（34 本 × 6 optimizer × n=3、15 評価クエリ・回答 270 本、1.221 USD）: `pawc` `qi_geo` 0.7043 vs `identity` 0.7078、mean_gain −0.0035（95% CI [−0.0648, +0.0658]）→ 不支持。**H3 不支持**。H4(a) `20261222T151637Z-5d14fd7a`（CBD ページ、`configs/live-cbd-queries.yaml` 17 本、0.206 USD）: 4/17 = 23.5%（参考値）、妥当性 4/5、編集 5 試行・自動採用 2。H4(b) `20261222T152127Z-dfaaf934`（CBX、0.319 USD）・`20261222T151852Z-ae5f289a`（CBD、0.343 USD）: `--live --force-search --heading-baseline` 15 クエリで web_search 15/15、対象 URL 引用 0/15・同一サイト引用 0/15 → **H4 は測った範囲で不支持**。`benchmarks/live/qi_geo_h1.py` のレポート見出しから「CBX 記事」を外した（CBD ページにも出ていた）。テスト 2 件追加（CBD クエリセット・設定）。protocol §11.13 | 費用計 2.216 USD（H3 1.349 + H4 0.867）、累計 約 11.27 USD（記録額）。`pytest -q` 987 passed、`check_docs_consistency` 0 violations。issue #28 クローズ |
| H3/H4 本格検証の設計とデータ（#28、2026-12-22） | H3 用の拡張言い換えセット `configs/live-cbx-paraphrases-expanded.yaml`（17 意図 × 4 本 = 68 本、`source: paraphrase`。主クエリと CBX 記事の見出し・本文だけから QI-GEO 出力を見ずに作成、既存 17 本セットとは重複なし）、実行用設定 `configs/live-cbx-qi-geo-h1-expanded.yaml`（68 本、上限 2.0 USD）と `configs/live-cbx-paraphrases-expanded-h2.yaml`（各意図 1・3 番目の 34 本 × 6 optimizer × n=3、上限 6.0 USD）、事前登録 protocol §9.5.4（H3a/H3b の判定基準・測定計画・費用、H4 の追加ページ CBD と実 GSE の実施可能な範囲）。`tests/unit/test_live_queries.py` に 2 件、`tests/unit/test_live_pool.py` と `tests/unit/test_live_qi_geo_h1.py` に設定のテスト各 1 件を追加 | 根拠は§9.5.1・§9.5.2 の既存基準の再利用で、閾値・プロンプト・ガードレールは不変。CBD ページは `fetch_article` で取得可能（28,637 文字、SHA-256 `a889e0f5…`、見出し 57 件）を確認。実サービス横断は他サービスの API キー・契約が無く未実施。費用 $0（API なし） |
| オーナー判断の個別 issue 化（#46〜#52、2026-12-22） | オーナー判断「個別 issue に分けたい」を受け、protocol §13.4 の残りのオーナー判断を項目ごとの issue に分割: #46 抽象評価文書の題材と本数、#47 意図インベントリの作り方、#48 判定の人手、#49 H2 の効果測定の規模、#50 ユーザー体験の対象と人数、#51 フィードバックの受け渡しと実行環境、#52 フィードバックを新しい設計にどう使うか（いずれもラベル `qi-geo`・`human-action`）。protocol §13.4 の 5（issue の切り方）は「個別 issue に分ける」で決定済みとした。#40 は設計の確定と実装のトラッキングとして残す。`AGENTS.md` §3.4・§3.5、`documents/schedule.md` §2.3（S15〜S21）、`docs/live-validation-protocol.md` §13.4 に反映、#40 にコメント | 費用 0 USD・API 呼び出しなし |
| H1 評価候補の切り替え判断の issue 化（#45、2026-12-22） | オーナーが #45（H1 の評価候補を段階 05.5 の `intents` に切り替えるか、protocol §13.4 の 9）を起票。`AGENTS.md` §3.4・§3.5、`documents/schedule.md` §2.3（S14 を未完了で追加）、`docs/live-validation-protocol.md` §13.4 に #45 を反映 | 費用 0 USD・API 呼び出しなし。いまの実装は従来どおり上位 5 ギャップ（事前登録のまま） |
| 段階 05.5 の検収とスキル更新（#40 関連、2026-12-22） | worker の実装（段階 05.5 検索意図推論）を検収し、6 コマンド（`ruff check`・`ruff format --check`・`pytest -q` 1023 passed・`verify_provenance`・`check_docs_consistency` 17 documents 0 violations・`doctor --skip-tests` ✅ 21 / ❌ 0 / ⏭ 1）を確認。ユーザーの AI エージェント向けスキル `skills/qigeo-page-review/SKILL.md` と `docs/user-feedback.md` を段階 05.5 に合わせて更新（§2 は意図・検索クエリ・根拠・アンカー・信頼度、`--live` の既定クエリは意図の `query`、推定検索意図が空のときはフォールバックせず 0 本で注記）。protocol §13.3(b)・§13.4 に評価候補の切り替え判断（#9）を追加。スレッド seo に通知 | 費用 0 USD・API 呼び出しなし |
| 段階 05.5 検索意図推論の追加（#40 関連、2026-12-22） | `src/qigeo/optimizers/qi_geo/intents.py` を新設し、段階 05 のあと・段階 06 の前に文書由来の入力（ブロック見出し・抜粋とアンカー、エンティティ・関係、coverage map、拡張概念）だけから検索意図（`intent`・文書の語を使った `query`・`anchor_id`・`confidence`・`rationale`、最大 `max_intents`）を推定する LLM 1 回の段階を追加。`QiGeoConfig.max_intents`（既定 5、最小 1）を追加し、`QiGeoOptimizer._run`・`analyze` と診断 JSON（`intents`）に組み込んだ。`page_report.py` の §2 は新しい表（意図・検索クエリ・根拠・アンカー・信頼度）を表示し、`--live` の既定クエリは各 intent の `query` を使う（旧形式の診断はギャップ概念にフォールバック）。テスト `tests/unit/test_qi_geo_intents.py` 14 件を追加し、scripted LLM の既存テストを更新。`docs/live-validation-protocol.md` §9.2・§9.3・§11.1.3、`README.md`、`docs/cli-guide.md`、`docs/owner-runbook.md`、`docs/user-feedback.md`、`skills/qigeo-page-review/SKILL.md` を更新 | 実 API は呼ばず費用 0 USD（Fake/scripted LLM のみ）、コミットは親が行う。`uv run pytest -q` 1023 passed、`ruff check .` / `ruff format --check .` / `verify_provenance.py` / `check_docs_consistency.py` / `doctor.py --skip-tests` 成功。既存プロンプト・閾値・ガードレール・事前登録の評価は不変 |
| page_report に `--max-intents` / `--max-gaps`（#53、2026-12-22） | `benchmarks/live/page_report.py` に `--max-intents`（既定 5）と `--max-gaps`（既定 5）を追加し、`parse_qi_geo_section({"max_intents": ..., "max_gaps": ...})` で optimizer に渡す（他の QI-GEO キーは共有既定のまま）。1 未満は argparse の引数エラー（終了コード 2、`_positive_int`）で拒否し、`PageReportConfig` でも `as_int(..., minimum=1)` で検証する。dry-run の行と `page_manifest.json`（`max_intents`・`max_gaps`・`config`・`qi_geo`・`intent_truncation`）と `page_report.md`（§1 の上限の行、「既定値以外の上限で実行」の注記、§3 の頭打ちの注記）に実効値と注記を出す。既定値（5 / 5）と既存の挙動・事前登録の評価は不変。段階 05.5・06 のプロンプトは上限の数値（`Return at most N ...`）だけを差し替え、構成・既定の閾値・ガードレール・`max_tokens_per_call` は変えていない。`docs/cli-guide.md` §8・`skills/qigeo-page-review/SKILL.md`・`README.md` §12.5・`docs/owner-runbook.md` §④・`docs/live-validation-protocol.md` §9.2/§13.3(b) を更新。テスト 17 件追加（`tests/unit/test_page_report.py`） | 費用 0 USD・API 呼び出しなし（Fake/scripted LLM のみ、ネットワーク不要）。`pytest -q` 1040 passed、`check_docs_consistency` 17 documents・0 violations、`doctor --skip-tests` 成功。実 API の再測定なし |

| H1 評価候補を `intents` に切り替える決定（#45、2026-12-22） | seo からの要求（段階 05.5 の実際の検索意図を評価に載せる）を受け、H1 の評価候補を従来の上位 5 ギャップから段階 05.5 の `intents` に切り替えることを決定した（オーナー判断待ちにしない）。旧い H1 の結果（§9.5.1・§11）は当時の記録として残し、新しい検証設計（#40）で `intents` を候補に新しい事前登録で測り直す。実装（`qi_geo_h1.py`・`qi_geo_h1_human.py` の候補抽出・妥当性ルーブリック・人手シート）は #40 で行う。protocol §13.3(b)・§13.4 の 9、`documents/schedule.md` §2.3（S14 完了）、issue #45 を更新 | 費用 0 USD・API 呼び出しなし。旧 H1 の結果と事前登録の記録は変更しない |

最終検証（2026-12-21、`page_report.py` 追加後、この worktree）: `uv run ruff check .` → All checks passed! / `uv run ruff format --check .` → 108 files already formatted / `uv run pytest -q` → **969 passed**（unit 952 + integration 17）/ `uv run python tools/verify_provenance.py` → OK / `uv run python tools/check_docs_consistency.py` → OK（16 documents、0 violations）/ `uv run python tools/doctor.py` → 結果 ✅ 22 / ❌ 0 / ⏭ 0。追跡ファイル・混入チェックは `documents/qi-geo-checklist.md` §5 を参照（追跡 169 ファイル、新規追跡ファイルは S フェーズの 6 件と `page_report.py` の 3 件、`.agents/skills/qigeo-goal/SKILL.md`、`Makefile`、`docs/cli-guide.md`、実験データ・回答・API キーはコミットしない）。
