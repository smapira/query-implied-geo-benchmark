# ライブ検証プロトコル（CBX ページ）

| 項目 | 値 |
|---|---|
| 文書ステータス | 第 2 版（issue #1、live 1/6）。issue #2〜#6 で追記・更新する（§6 は #3 のベースライン計測、§7 は #4 の固定プール GEO 比較） |
| 作成日 | 2026-12-20 |
| 対象ページ | https://www.thch-vape.shop/guide/substance/cbx（物質辞典 CBX ページ） |
| クエリセット | `configs/live-cbx-queries.yaml`（17 本: `gsc` 14 / `article` 3） |
| 関連 issue | #7（全体ゴール: 自社サイト CBX ページでの GEO/QI-GEO ライブ検証）/ #1（本タスク: 対象データの取り込みと検証設計） |
| 実装 | `benchmarks/live/article.py`、`benchmarks/live/queries.py`、`benchmarks/live/runner.py`、`benchmarks/live/pool.py`、`benchmarks/live/pool_runner.py`、`benchmarks/live/_common.py`、`configs/live-cbx.yaml`、`configs/live-cbx-pool.yaml` |
| 既存評価との関係 | `README.md` §5（評価指標）、`docs/reproduction-protocol.md`（固定プール GEO-Bench の再現手順） |

本書は、固定プール評価（GEO-Bench）とは別に、公開済みの自社記事を対象として
生成 AI 検索（GSE）での引用状況を測るための初版設計である。本タスク（#1）では
対象データの取り込みと設計までを扱い、実 API を使った計測は後続 issue（#2〜#4）で行う。

---

## 1. 目的

### 1.1 何を測るか

生成 AI 検索（以下 GSE）における「自社コンテンツが引用されるか」を、
実際の公開記事と実際の検索クエリで測る。対象は自社サイト thch-vape.shop の
CBX ページ（§2.1）で、GEO / QI-GEO の手法を適用した前後の差分を比較できる形にする。

### 1.2 二関門モデル

既存の固定プール評価（GEO-Bench）は、候補文書を与えられた状態で「回答がどの文書を
引用するか」だけを測る。実サービスでは、その手前に「検索エンジンがどのページを
取得し、どのページを回答生成に使うかを選ぶ」過程がある。本書ではこの 2 段階を
二関門と呼び、両方を分けて測る。

- 関門①（取得・選択）: 検索エンジンがクエリに対して候補を集め、どのページを使うかを
  選ぶ段階。対象ページがそもそも候補に入るか（検索結果に現れるか）、使われたか。
- 関門②（生成・引用）: 選ばれたページから回答を生成し、引用 URL・引用位置を出す段階。

固定プール GEO-Bench は関門②のみを測る。実サイトでの検証では関門①も必要なので、
GSE が発行した検索クエリと参照 URL を記録して両関門を分離する（§3）。

```mermaid
flowchart TD
    Q["検索クエリ（configs/live-cbx-queries.yaml）"] --> A
    subgraph Gate1["関門① 取得・選択"]
        A["検索エンジンが候補ページを集める"] --> B["使うページを選ぶ"]
    end
    subgraph Gate2["関門② 生成・引用"]
        C["回答を生成する"] --> D["引用 URL と引用位置を出す"]
    end
    B --> C
    D --> M["計測: 対象ページ引用率・サイト引用率・引用位置・引用シェア・検索クエリ・usage / 費用"]
    F["固定プール GEO-Bench"] -.->|"ここだけを測る"| Gate2
    P["CBX ページ（本検証の対象）"] -.-> B
```

### 1.3 本タスク（#1）の範囲

- 対象ページの取得と本文抽出、URL 正規化（`benchmarks/live/article.py`）。
- GSC の上位クエリを主軸にしたクエリセット（`configs/live-cbx-queries.yaml`、
  `benchmarks/live/queries.py`）。
- 本書（指標定義と手順の初版）。

実 GSE 回答の取得（#2）、ライブ計測ランナーとベースライン計測（#3）、
公開後の効果測定手順と QI-GEO 接続（#5）、ドキュメント整備（#6）は後続 issue で行う。
固定プール GEO 比較（#4）は §7 に記載した。

---

## 2. 対象

### 2.1 対象ページ

| 項目 | 値 |
|---|---|
| URL | https://www.thch-vape.shop/guide/substance/cbx |
| 取得方法 | `benchmarks/live/article.py::fetch_article`（標準ライブラリ `urllib.request` のみ） |
| 取得日 | 2026-12-20（UTC。観測時刻は 2026-12-20T16:58Z） |
| title（`og:title`） | CBX とは？成分・規制・安全性の現状（2026年版） |
| h1 | CBX とは？成分・規制・安全性の現状（2026年版） |
| 更新日（JSON-LD `dateModified`） | 2026-12-20 |
| ページ内の版表示 | `ページ Version：3.6`（本文冒頭の記載） |
| 抽出本文 | 20,181 文字（空白正規化後、`Article.body_text`） |
| 抽出本文の SHA-256 | `0b1f3041dcd95a2ba061f54cb1f527f7aaa5591b36ce318e9766f5a4c6b5c8ae` |
| JSON-LD `@type` | `Organization`, `Article`, `FAQPage`, `BreadcrumbList` |
| クライアント | `benchmarks/live/article.py::USER_AGENT`（`qigeo-live-validation/0.1`） |

抽出は `<article class="ed-article">` を本文コンテナとし、ナビ・パンくず・サイドバー・
フッタ・script/style・目次・PR カード・共有・コメント等を除く。除外規則は
`benchmarks/live/article.py` の `_SKIP_TEXT_TAGS` / `_NON_CONTENT_CLASSES` にあり、
リポジトリには HTML も本文も保存していない（取得のたびにライブで取り直す）。

サイトが配信する HTML はリクエストごと・User-Agent ごとにプロモーション
ウィジェット（`おすすめ商品`、`CBXランキング（直近14日・売上順）` 等）の
挿入位置と有無が変わる（2026-12-20 実測: 同一時刻の 2 リクエストで
20,198 / 20,218 文字）。ウィジェットの見出しクラス（`ed-heading-with-icon`）も
除外対象にしたところ、ウィジェットの有無に関わらず抽出本文と SHA-256 が一致した
（同時刻の 4 連続取得で同一）。

上記の値は 2026-12-20 時点の取得結果である。記事が更新されれば変わるため、計測のたびに
`Article.sha256` と `Article.updated_at` を記録し、同一本文で比較しているかを確かめる。
比較は同じクライアント（`USER_AGENT`）で取り直した本文同士でのみ行う。

### 2.2 クエリセット

| 項目 | 値 |
|---|---|
| ファイル | `configs/live-cbx-queries.yaml` |
| 本数 | 17 本（`source: gsc` 14 本、`source: article` 3 本） |
| 取得元の区別 | `gsc`: Google Search Console が当該ページに対して実際に記録した検索語 / `article`: 記事の見出しと FAQ から補完した検索語 |
| GSC 側の条件 | サイト `https://www.thch-vape.shop/`、期間 2026-09-21〜2026-12-20、`dimensions: [query]`、`dimensionFilterGroups` でページ URL を完全一致に限定 |
| 読み込み・検証 | `benchmarks/live/queries.py::load_queries`（空・重複・必須キー・未知キーを検証、`tests/unit/test_live_queries.py`） |
| バージョン管理 | ファイルの変更履歴で追う（YAML 内にバージョン番号は持たない） |

クエリ一覧（`query` / `source`）:

| # | クエリ | source |
|---|---|---|
| 1 | `cbx リキッド 違法` | gsc |
| 2 | `cbx 大麻` | gsc |
| 3 | `cbxリキッド やばい` | gsc |
| 4 | `cbx 違法` | gsc |
| 5 | `cbx 成分` | gsc |
| 6 | `cbx 規制` | gsc |
| 7 | `cbx カンナビノイド` | gsc |
| 8 | `cbx リキッド` | gsc |
| 9 | `cbx とは 大麻` | gsc |
| 10 | `cbx 薬物` | gsc |
| 11 | `cbx cbd 違い` | gsc |
| 12 | `cbx 効果` | gsc |
| 13 | `cbx 合法` | gsc |
| 14 | `cbx とは` | gsc |
| 15 | `cbx 安全性` | article |
| 16 | `cbx 指定薬物` | article |
| 17 | `cbx coa` | article |

GSC の数値（表示回数・クリック数・表示順位）は選定の根拠として使うが、
リポジトリには書かない（§5.3）。

---

## 3. 指標定義

すべての指標は「クエリ × 回答」の単位で計算し、クエリ単位で集約する。
1 クエリあたり回答が n 本（§4.4）なら、1 クエリあたり n 本の回答が対象になる。

| 記号 / 名称 | 定義 | 備考 |
|---|---|---|
| 対象ページ引用率 | 対象ページの URL を引用した回答数 ÷ 全回答数 | 既存の Citation Rate（`benchmarks/metrics/citation_rate.py`）と同じ形。URL は `normalize_url` 後に比較（クエリパラメータとフラグメントの違いを無視） |
| サイト引用率 | 対象サイト（`target_site`、https://www.thch-vape.shop）配下のいずれかの URL を引用した回答数 ÷ 全回答数 | 対象ページ以外のページが選ばれた場合（関門①で別ページが採用された等）を区切るため |
| 引用位置 | 回答内で対象ページが初めて引用された位置（1 始まりの引用番号）。複数回引用された場合は最初の位置 | 位置が小さいほど回答の先頭で使われている。引用が無い回答は欠損として集計から除き、母数を表記する |
| 引用シェア | 回答の全引用のうち対象ページ（またはサイト）が占める割合。クエリ単位では「対象ページ引用回数 ÷ 全引用回数」 | 対象ページが「唯一の引用」か「多数の候補の 1 つ」かを区別する |
| 検索クエリ | GSE が回答生成のために発行した検索クエリ（web_search ツール呼び出し）。件数・文字列・対象ページの URL が検索結果に含まれたかを記録 | 関門①の観測値。同じクエリが何回使われたかも数える |
| usage | `prompt_tokens` / `completion_tokens` / `total_tokens`（API 応答の usage）。web_search ツールの回数も併記 | 既存 `benchmarks/metrics/cost.py` と同じ単位 |
| 費用 | usage と `configs/pricing.yaml` の単価表から算出した USD（`cost_usd`）。単価未登録なら `null` | 1 クエリあたり、および全クエリ合計で記録 |

補助情報（派生指標ではないが必ず記録する）: 回答本文、引用 URL 一覧、引用位置の系列、
モデル名、取得日時、`Article.sha256`、クエリセットファイルのパスと本数。

---

## 4. 手順

### 4.1 対象記事の取得

```python
from benchmarks.live.article import fetch_article
article = fetch_article("https://www.thch-vape.shop/guide/substance/cbx")
```

- 標準ライブラリのみ（追加依存なし）。HTTP エラー・タイムアウトは `ArticleFetchError`、
  本文が極端に短い（1,000 文字未満）場合は `ArticleExtractionError` になる。
- 取得した HTML・本文はリポジトリに保存しない。記録するのは `Article` の各フィールド
  （§3 の補助情報）と、必要なら `experiments/` 配下の一時ファイルのみ。

### 4.2 クエリセットの読み込み

```python
from benchmarks.live.queries import load_queries
queries = load_queries("configs/live-cbx-queries.yaml")
```

### 4.3 実 GSE 回答の取得（後続 issue #2）

OpenAI Responses API の `web_search` ツールで回答を得る。

- 回答の注釈（annotations）から引用 URL と引用位置を取り出す。
- ツール呼び出しから GSE が発行した検索クエリを取り出す。
- 認証情報は環境変数（`OPENAI_API_KEY`）からのみ読み込み、値はログ・文書・結果に
  書かない（`README.md` §12.4 と同じ扱い）。
- 取得クライアント本体は issue #2 で実装する。本書は「何を取り、どう記録するか」だけを
  定める。

### 4.4 サンプリング

- 1 クエリあたり n 本の回答を取得する。温度などの生成パラメータは固定し、
  n・パラメータ・モデル名・取得日時を記録する。
- 1 クエリの同時実行数を増やすと応答とは関係なく検索結果が揺れるため、
  リクエストは直列で行い、再試行回数とエラーを記録する。
- 全クエリの取得は 1 回の実行（run）としてまとめ、`run_id` を払う。

### 4.5 前後比較の考え方

- 比較は「同じクエリセットを使い、記事の状態だけを変えて、時点の異なる 2 回の
  実行を比べる」形にする。記事の改訂前後で `Article.sha256` が変わったことを
  確認してから比較し、sha256 が同じなら改訂が反映されていないとみなす。
- クエリセットも変更しない。クエリを追加する場合は、追加前のセットに戻して再測定
  できるように、ファイルの差分で分かる状態を保つ。
- GSE の検索結果は時事に依存して変わる。同じ記事、同じクエリでも日を空けて実行すれば
  結果は同じにならない。差分の解釈は「同じ日の 2 回の差」ではなく「同じモデル・同じ
  クエリ・別日の差」として扱う。
- ベースラインの取得は issue #3（§6）、CBX 記事での固定プール GEO 比較は issue #4（§7）、
  公開後の効果測定手順と QI-GEO 接続は issue #5 で行う。

### 4.6 記録先

- 実行結果（回答本文・引用 URL・usage・費用など）は `experiments/<run_id>/` に保存する。
  `experiments/` は `.gitignore` 対象で、結果はコミットしない。
- リポジトリに残すのは、集計値の要約と再現手順を書いたドキュメント、および
  入力（クエリの文字列、対象 URL）のみ。

---

## 5. 制約

### 5.1 本番記事はこのリポジトリから編集しない

対象ページは本番サイトの公開記事である。本文の修正は別リポジトリで行い、サイト側の
コンテンツゲート（法規制確認・出典・エビデンスグリッドなど）を通す。
このリポジトリは取得と計測のみを行う。

### 5.2 第三者の本文をコミットしない

取得したページ本文、GSE の回答本文、検索結果のスニペットなど、第三者のコンテンツを
含むデータはコミットしない。テストは合成 HTML・合成 YAML で書く（ネットワーク不要）。

### 5.3 GSC の生値をコミットしない

GSC の表示回数・クリック数・表示順位は `configs/live-cbx-queries.yaml` に書かない。
クエリ文字列と、選定理由の短いメモだけを残す。生データは `experiments/`（`.gitignore`）
または作業ツリー外に置く。`netloom` のキャッシュ（`.cassettes/`）もコミットしない。

### 5.4 秘密情報

API キー等は環境変数経由でのみ渡し、ファイル・ログ・結果・文書に書かない。
`.env` は `.gitignore` 対象。

### 5.5 非決定性

GSE の検索結果と引用位置は、検索エンジンの索引更新・時事性・モデルのバージョンに
依存して変わる。同一条件での完全一致は期待せず、同じ入力でも日を空ければ差分が出る
ことを前提に、実行日時・モデル名・usage と合わせて記録する。

---

## 6. 現状ベースライン（2026-12-20 計測）

### 6.1 条件

| 項目 | 値 |
|---|---|
| 実行日時 (UTC) | 2026-12-20T17:26:27Z〜2026-12-20T17:27:39Z（実行時間 72.0 秒） |
| run_id | `20261220T172627Z-eafbc856` |
| モデル（設定） | `gpt-5.4-mini` |
| 報告モデル（スナップショット） | `gpt-5.4-mini-2026-03-17` |
| 対象ページ / サイト | https://www.thch-vape.shop/guide/substance/cbx / https://www.thch-vape.shop |
| クエリセット | `configs/live-cbx-queries.yaml`（17 本: `gsc` 14 / `article` 3） |
| 反復数 | 1（17 クエリ × 1 回 = 17 回答） |
| 設定 | `configs/live-cbx.yaml` |
| 実行コマンド | `set -a; . ./.env; set +a; uv run python benchmarks/live/runner.py --config configs/live-cbx.yaml` |
| usage (prompt / completion / total) | 123,324 / 5,237 / 128,561 |
| 費用 (USD) | 0.116060（`configs/pricing.yaml` のトークン単価のみ。web_search ツール呼び出し自体の追加課金は含まない） |

基本の計測は 17 クエリ × 反復 1 回。加えて非決定性の確認用に 2 クエリ
（`cbx 大麻`、`cbx とは`）× 反復 2 回を別 run で計測した（§6.4）。
生データ（回答本文は保存せず、文字数・SHA-256・引用 URL・usage 等）は
`experiments/<run_id>/`（`.gitignore`）にあり、リポジトリには集計と手順だけを残す。

### 6.2 集計結果

| 指標 | 値 |
|---|---|
| 対象ページ引用率 | 0 / 17 (0.0%) |
| サイト引用率 | 0 / 17 (0.0%) |
| 引用シェア平均 | 0.0000（算出対象 17 回答、start_index/end_index 欠損の対象引用は 0 件） |
| 引用数 | 合計 23（1 回答あたり平均 1.35） |
| 検索クエリ数平均 | 1.35（合計 23） |
| 引用が 1 件も無い回答 | 6 回答（うち 5 は web_search 未実行、`cbx coa` は検索 2 回で引用 0） |

対象ページ・対象サイトとも 17 回答中 0 回答でのみ引用された。対象引用が無いため、
引用位置（`first_citation_position` / `first_citation_char_index`）は全クエリで欠損
（`null`）になる。

### 6.3 クエリごとの結果（17 クエリ × 反復 1）

| # | クエリ | source | 対象ページ引用 | サイト引用 | 引用シェア | 引用数 | 検索クエリ数 |
|---|---|---|---|---|---|---|---|
| 1 | `cbx リキッド 違法` | gsc | なし | なし | 0.000 | 3 | 3 |
| 2 | `cbx 大麻` | gsc | なし | なし | 0.000 | 0 | 0 |
| 3 | `cbxリキッド やばい` | gsc | なし | なし | 0.000 | 0 | 0 |
| 4 | `cbx 違法` | gsc | なし | なし | 0.000 | 2 | 2 |
| 5 | `cbx 成分` | gsc | なし | なし | 0.000 | 2 | 2 |
| 6 | `cbx 規制` | gsc | なし | なし | 0.000 | 0 | 0 |
| 7 | `cbx カンナビノイド` | gsc | なし | なし | 0.000 | 2 | 2 |
| 8 | `cbx リキッド` | gsc | なし | なし | 0.000 | 1 | 1 |
| 9 | `cbx とは 大麻` | gsc | なし | なし | 0.000 | 2 | 2 |
| 10 | `cbx 薬物` | gsc | なし | なし | 0.000 | 2 | 1 |
| 11 | `cbx cbd 違い` | gsc | なし | なし | 0.000 | 0 | 0 |
| 12 | `cbx 効果` | gsc | なし | なし | 0.000 | 0 | 0 |
| 13 | `cbx 合法` | gsc | なし | なし | 0.000 | 3 | 2 |
| 14 | `cbx とは` | gsc | なし | なし | 0.000 | 2 | 2 |
| 15 | `cbx 安全性` | article | なし | なし | 0.000 | 3 | 2 |
| 16 | `cbx 指定薬物` | article | なし | なし | 0.000 | 1 | 2 |
| 17 | `cbx coa` | article | なし | なし | 0.000 | 0 | 2 |

### 6.4 反復による非決定性の確認（2 クエリ × 反復 2）

| 項目 | 値 |
|---|---|
| 実行日時 (UTC) | 2026-12-20T17:29:02Z〜2026-12-20T17:29:16Z（実行時間 14.1 秒） |
| run_id | `20261220T172902Z-bfcf0c15` |
| クエリ | `cbx 大麻`、`cbx とは`（各反復 2 回 = 4 回答） |
| モデル / 報告モデル | `gpt-5.4-mini` / `gpt-5.4-mini-2026-03-17` |
| usage (prompt / completion / total) | 21,828 / 882 / 22,710 |
| 費用 (USD) | 0.020340（トークン単価のみ） |
| 集計 | 対象ページ引用率 0/4 (0.0%)、サイト引用率 0/4 (0.0%)、引用シェア平均 0.0000、検索クエリ数平均 0.50 |

| クエリ | 反復 | 対象ページ引用 | サイト引用 | 引用数 | 検索クエリ数 |
|---|---|---|---|---|---|
| `cbx 大麻` | 1 | なし | なし | 0 | 0 |
| `cbx 大麻` | 2 | なし | なし | 0 | 0 |
| `cbx とは` | 1 | なし | なし | 0 | 0 |
| `cbx とは` | 2 | なし | なし | 4 | 2 |

同じクエリ `cbx とは` でも、基本計測では引用 2 件・検索クエリ 2 本、反復確認の
1 回目は検索なし・引用 0 件、2 回目は引用 4 件（`en.wikipedia.org`、
`eow.alc.co.jp`、`ja.wikid.org`、`www.otaymesa.org`）・検索クエリ 2 本だった。
`cbx 大麻` は runner の計測 3 回とも web_search を呼ばず引用 0 件だった
（§6.6 の補足確認の直接呼び出しでも同様）。

### 6.5 観察

- **対象ページ・サイトは一度も引用されなかった**（17 クエリ × 1 回で 0/17、追加の
  2 クエリ × 2 回でも 0/4）。生成 AI 検索は今回のクエリ・モデル・時点では
  自社 CBX ページを回答の引用元にしていない。
- **引用された競合ドメイン**: 合計 23 引用の上位は `coinmarketcap.com` 3、
  `en.wikipedia.org` / `pmc.ncbi.nlm.nih.gov` / `www.jstage.jst.go.jp` /
  `www.leafly.com` / `www.mhlw.go.jp` が各 2。ほかに行政・学術
  （`www.ncd.mhlw.go.jp`、`pubmed.ncbi.nlm.nih.gov`）、大麻情報（`weedyyz.jp`）、
  別概念・企業（`jp.yna.co.kr`、`www.koreatimes.co.kr`、
  `www.crossborderxpress.com`、`www.cbcxtrading.com`、`www.elliptic.co`、
  `www.cybrexa.com`、`patents.google.com`）が並ぶ。
- **「CBX」の曖昧性**: 検索クエリには EXO-CBX の契約・訴訟、暗号資産 CBX、
  Cross Border Xpress / China Railway、医学略語 COA など別概念が混ざり、回答も
  別概念に寄っている。`cbx リキッド` でも特許・公的資料が引用され、自社ページには
  到達していない。
- **検索クエリの傾向**: 17 クエリ中 12 クエリで web_search が使われ、合計 23 本の
  検索クエリ（平均 1.35）が発行された。日英を混ぜたクエリや
  `site:pubmed.ncbi.nlm.nih.gov` のような限定指定もあった。逆に 5 クエリでは
  web_search 呼び出し自体が無く、引用も 0 件だった。
- **引用されていない（not cited）クエリ**: 全 17 クエリ（対象ページ・サイトとも）。
  特に `cbx とは`、`cbx とは 大麻`、`cbx 大麻` のような一般語は別概念に解かれやすい。
  規制・成分系（`cbx 規制`、`cbx 成分`、`cbx 指定薬物`）では公的・学術ソースが
  引用されたが、自社ページは出ていない。`cbx coa` は検索 2 回でも引用 0 件だった。

### 6.6 注意

- 基本計測は 1 クエリあたり 1 回であり、分散は未評価。追加の 2 クエリ反復でも
  同じクエリで検索有無・引用数が変わったため、1 回の結果を確定的な引用率と
  みなさない。変更後の比較（§4.5）は同じ条件で複数回実行し、日時・モデル
  スナップショット・usage と合わせて比べる。
- web_search の候補一覧（検索結果のページ集合）は取れない。引用 URL は回答の
  注釈（`url_citation`）ベースであり、注釈が無い回答でもページを使っている
  可能性はある（web_search を呼ばなかった回答は候補自体が無い）。
- 引用 URL は注釈ベースなので、関門①（取得・選択）と関門②（生成・引用）を
  分離できない。対象ページが検索結果に含まれたかは別途、検索 API や
  `web_search_call` の詳細で確認する必要がある。
- 費用は `configs/pricing.yaml` のトークン単価のみの概算。web_search ツール
  呼び出し自体の追加課金は pricing に無いため含まない。
- 回答本文はリポジトリに保存せず、`experiments/` の `live_results.jsonl` には
  文字数・SHA-256・引用・usage のみを記録している。GSC の数値は書かない。
- 計測に使った API 呼び出しは基本 17 + 反復確認 4 + 補足確認 1
  （`cbx 大麻` を直接 1 回叩き、web_search_call が無い応答には注釈が付かないことを
  確認）= 22 回。runner が集計した費用は 0.116060 + 0.020340 = 0.136400 USD、
  補足確認分（約 0.0046 USD）を含めた概算は約 0.141 USD。

---

## 7. 固定プール GEO 比較（関門②、issue #4）

### 7.1 目的と範囲

§1.2 の関門②（生成・引用）を、ライブ `web_search` が引用した外部ページから作った
固定候補プールで測る。関門①（検索エンジンが候補を集め、どのページを使うかを選ぶ
段階）は測らない。対象は CBX 記事で、実装は次の 3 つ。

- `benchmarks/live/pool.py`: 引用 URL の絞り込み（対象サイト除外・正規化 URL で
  重複排除・上位 N 件）、ページ取得と本文抽出（`benchmarks/live/article.py`）、
  切り詰め、競合 0 件クエリのスキップ、`BenchItem` 相当の構築（対象記事を
  `target_index = 0`、`item_id = live-cbx:<query>`、
  `dataset_revision = live-cbx-pool-v1`）。
- `benchmarks/live/pool_runner.py`: 比較ランナー（CLI `--config` / `--dry-run`）。
  既存の回答プロンプト（`### Source N:`、`benchmarks/evaluators/answer_generator.py`）、
  optimizer レジストリ、指標（`citation_rate` / `word_count_impression` / `pawc`
  paper モード、派生指標）、費用計算（`execution_cost`）、LLM キャッシュ
  （`CachedLLMClient`）を再利用する。
- `configs/live-cbx-pool.yaml`: 実行条件とクエリ選択。

第三者ページの本文はメモリ上でのみ扱い、`results.jsonl` には URL・文字数・SHA-256・
引用だけを記録する。最適化文書（対象記事由来）だけを
`experiments/<run_id>/optimized_documents/` に保存する。`experiments/` は
`.gitignore` 対象で、第三者本文はコミットしない。

### 7.2 条件

| 項目 | 値 |
|---|---|
| 実行日時 (UTC) | 2026-12-20T18:05:05Z〜2026-12-20T18:06:55Z（実行時間 109.1 秒） |
| run_id | `20261220T180505Z-2bbed3db` |
| 生データ | `experiments/20261220T180505Z-2bbed3db/`（`manifest.json` / `results.jsonl` / `report.md` / `optimized_documents/`。`.gitignore`） |
| モデル（設定 / 報告） | `gpt-5.4-mini` / `gpt-5.4-mini-2026-03-17` |
| 温度 / n（回答数・クエリあたり） / max_tokens | 0.7 / 3 / 1024 |
| 対象ページ / サイト | https://www.thch-vape.shop/guide/substance/cbx / https://www.thch-vape.shop |
| 対象記事 | 抽出 20,181 文字、SHA-256 `0b1f3041dcd9…`（§2.1 と同一）。プール用に先頭 6,000 文字へ切り詰め（`truncated = true`） |
| クエリセット | `configs/live-cbx-queries.yaml` の 17 本から選択 5 本（§7.3） |
| optimizer | `identity`, `original_geo_statistics_addition`, `original_geo_cite_sources`, `original_geo_quotation_addition`, `generic_llm` |
| プール | 外部引用 URL の上位 4 件まで取得、本文 6,000 文字切り詰め、取得タイムアウト 30 秒 |
| 設定 | `configs/live-cbx-pool.yaml` |
| 実行コマンド | `set -a; . ./.env; set +a; uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-pool.yaml` |
| 予算 | 上限 10 USD。回答生成前の見積 0.324645 USD（実行前累積 0.092660 + 回答フェーズ 0.231985）で判定し実行。実測 0.169957 USD |
| usage (prompt / completion / total) | 109,759 / 19,475 / 129,234 |
| 費用 (USD) | 0.169957（トークン単価のみ。web_search ツール追加課金とページ取得通信費は含まない） |
| キャッシュ | 最適化・回答生成は `CachedLLMClient`（`experiments/.cache/llm_cache.jsonl`）。web_search とページ取得は非キャッシュ |

クエリ選択スキャン（§7.3）の 0.048860 USD を合わせると約 0.219 USD。

### 7.3 クエリ選択の規則と結果

1. `configs/live-cbx-queries.yaml` の 17 本から、issue #4 の候補 5 本
   （`cbx リキッド 違法`, `cbx 成分`, `cbx 規制`, `cbx とは 大麻`, `cbx 指定薬物`）
   と、§6 ベースラインで引用数が多かった 2 本（`cbx 安全性`, `cbx 合法`）を
   事前に選ぶ。
2. 7 本をライブ `web_search` で 1 回ずつスキャンし、引用された外部 URL
   （対象サイト除外・正規化 URL で重複排除、最大 4 件）の数を数える。
3. 外部 URL 数の多い順に 5 本を採用する（2 件以上を優先し、足りなければ 1 件を
   加える）。`configs/live-cbx-pool.yaml` にはファイル順で並べる。

スキャン実測（2026-12-20T18:03:55Z〜、run `20261220T180355Z-scan`、0.048860 USD）:

| クエリ | 引用数 | 外部 URL 数 | 採否 |
|---|---|---|---|
| `cbx 安全性` | 5 | 3 | 採用 |
| `cbx リキッド 違法` | 4 | 2 | 採用 |
| `cbx とは 大麻` | 2 | 2 | 採用（実行時に競合取得失敗でスキップ） |
| `cbx 指定薬物` | 2 | 2 | 採用（実行時に引用 0 件でスキップ） |
| `cbx 成分` | 1 | 1 | 採用（実行時に引用 0 件でスキップ） |
| `cbx 規制` | 0 | 0 | 不採用 |
| `cbx 合法` | 0 | 0 | 不採用 |

実行時は `web_search` を再実行するため、引用先はスキャンと一致しない（§6.4 と同じ
非決定性）。実行時のプール構築で、引用外部 URL が 0 件のクエリは
`no_external_citations`、外部 URL はあるが競合がすべて取得・抽出失敗したクエリは
`no_competitors_after_fetch` としてスキップし、記録する。

### 7.4 optimizer 別結果

最適化は optimizer ごとに 1 回だけ、対象 CBX 記事（切り詰め後 6,000 文字）に適用する
（評価クエリは最適化に渡さない）。`identity` は LLM を呼ばない。最適化文書の
文字数と SHA-256（先頭 12 桁）:

| optimizer | 最適化後 chars | 元 sha256 | 最適化後 sha256 | 費用 (USD) |
|---|---|---|---|---|
| `identity` | 6,000 | `a70917c61297` | `a70917c61297` | 0.000000 |
| `original_geo_statistics_addition` | 3,567 | `a70917c61297` | `e1a82db914ad` | 0.018004 |
| `original_geo_cite_sources` | 4,263 | `a70917c61297` | `e2dc88473068` | 0.017939 |
| `original_geo_quotation_addition` | 665 | `a70917c61297` | `8e34e65e9bd7` | 0.005625 |
| `generic_llm` | 4,404 | `a70917c61297` | `8f8106f9b0e5` | 0.017764 |

完全な SHA-256 と最適化文書は `experiments/<run_id>/manifest.json`、
`results.jsonl`、`optimized_documents/` にある。

主指標 `pawc` を対象（`target_index = 0`）に対して計算した平均（評価クエリごとの
値の単純平均、評価クエリ 2 本）:

| optimizer | citation_rate 平均 | word_count_impression 平均 | pawc 平均 |
|---|---|---|---|
| `identity` | 1.0000 | 0.8972 | 0.8972 |
| `original_geo_statistics_addition` | 1.0000 | 0.8018 | 0.7529 |
| `original_geo_cite_sources` | 1.0000 | 0.7778 | 0.7297 |
| `original_geo_quotation_addition` | 0.1667 | 0.0417 | 0.0417 |
| `generic_llm` | 1.0000 | 0.8063 | 0.8063 |

`identity` に対する派生指標（評価クエリ 2 本、主指標 `pawc` と副次指標
`citation_rate`）:

| optimizer | metric | mean_gain | win_tie_rate | worst_case_performance | downside_risk |
|---|---|---|---|---|---|
| `identity` | pawc | 0.0000 | 1.0000 | 0.0000 | 0.0000 |
| `original_geo_statistics_addition` | pawc | -0.1443 | 0.5000 | -0.2886 | 0.0417 |
| `original_geo_cite_sources` | pawc | -0.1675 | 0.0000 | -0.2389 | 0.0331 |
| `original_geo_quotation_addition` | pawc | -0.8556 | 0.0000 | -1.0000 | 0.7528 |
| `generic_llm` | pawc | -0.0909 | 0.5000 | -0.1817 | 0.0165 |
| `identity` | citation_rate | 0.0000 | 1.0000 | 0.0000 | 0.0000 |
| `original_geo_statistics_addition` | citation_rate | 0.0000 | 1.0000 | 0.0000 | 0.0000 |
| `original_geo_cite_sources` | citation_rate | 0.0000 | 1.0000 | 0.0000 | 0.0000 |
| `original_geo_quotation_addition` | citation_rate | -0.8333 | 0.0000 | -1.0000 | 0.7222 |
| `generic_llm` | citation_rate | 0.0000 | 1.0000 | 0.0000 | 0.0000 |

### 7.5 クエリ別結果

| クエリ | 状態 | 引用数 | 外部 URL 数 | 競合数 | 備考 |
|---|---|---|---|---|---|
| `cbx リキッド 違法` | 評価 | 4 | 2 | 1 | 競合 1 件（厚労省 薬物データ集）。1 件は本文抽出失敗（638 文字 < 1,000）、重複 2 件 |
| `cbx 安全性` | 評価 | 4 | 3 | 3 | 競合 3 件（いずれも CoinMarketCap の暗号資産 CBX ページ）。重複 1 件 |
| `cbx とは 大麻` | スキップ | 2 | 2 | 0 | 競合 2 件が取得失敗（HTTP 403 / 406） |
| `cbx 成分` | スキップ | 0 | 0 | 0 | 引用外部 URL なし |
| `cbx 指定薬物` | スキップ | 0 | 0 | 0 | 引用外部 URL なし |

評価クエリ × optimizer の指標（`target_index = 0`、n = 3 回答の平均）:

| クエリ | optimizer | citation_rate | word_count_impression | pawc |
|---|---|---|---|---|
| `cbx リキッド 違法` | `identity` | 3/3 (100.0%) | 0.7944 | 0.7944 |
| `cbx リキッド 違法` | `original_geo_statistics_addition` | 3/3 (100.0%) | 0.6035 | 0.5058 |
| `cbx リキッド 違法` | `original_geo_cite_sources` | 3/3 (100.0%) | 0.5556 | 0.5556 |
| `cbx リキッド 違法` | `original_geo_quotation_addition` | 1/3 (33.3%) | 0.0833 | 0.0833 |
| `cbx リキッド 違法` | `generic_llm` | 3/3 (100.0%) | 0.6127 | 0.6127 |
| `cbx 安全性` | `identity` | 3/3 (100.0%) | 1.0000 | 1.0000 |
| `cbx 安全性` | `original_geo_statistics_addition` | 3/3 (100.0%) | 1.0000 | 1.0000 |
| `cbx 安全性` | `original_geo_cite_sources` | 3/3 (100.0%) | 1.0000 | 0.9039 |
| `cbx 安全性` | `original_geo_quotation_addition` | 0/3 (0.0%) | 0.0000 | 0.0000 |
| `cbx 安全性` | `generic_llm` | 3/3 (100.0%) | 1.0000 | 1.0000 |

### 7.6 観察と限界

- **関門②だけの計測であり、§6 のライブ引用率とは比較できない**。§6 では対象ページが
  一度も引用されなかった（0/17）が、本比較では対象記事を固定プールの Source 1 に
  必ず入れるため、`identity` でも citation_rate は 1.0000（6/6 回答）になった。
  本結果は「候補に含まれたとき回答生成が対象を引用するか」を測っており、
  検索結果に対象ページが現れるか（関門①）は測っていない。
- **optimizer の差はサンプル不足で結論不能**。評価できたのは 2 クエリ × 3 回答
  = 1 クエリあたり 3 回答、合計 6 回答で、5 クエリ中 3 クエリがスキップされた。
  `pawc` の平均は `identity` 0.8972 に対して `generic_llm` 0.8063、
  `original_geo_statistics_addition` 0.7529、`original_geo_cite_sources` 0.7297、
  `original_geo_quotation_addition` 0.0417 で、今回の条件ではどの optimizer も
  `identity` を上回らなかった。ただし差は 1〜2 クエリの結果に強く依存し、
  有意な差とは言えない。
- **`original_geo_quotation_addition` の出力が極端に短い**（6,000 → 665 文字）。
  この optimizer は対象を引用する回答が減り（citation_rate 0.1667）、
  `pawc` も大きく下がった。プロンプトの指示に従って引用だけを返した結果と
  考えられ、出力長の差が指標に直結している。
- **プールの質と偏り**。プールは「そのクエリのライブ `web_search` 回答が引用した
  外部ページ」であり、検索結果の全候補ではない。`cbx 安全性` の競合 3 件は
  CoinMarketCap の暗号資産 CBX ページで、物質としての CBX とは別概念だった。
  `cbx リキッド 違法` は競合 1 件（厚労省の薬物データ集）で、他 1 件は本文抽出
  失敗（638 文字 < 1,000）だった。このように「CBX」の曖昧性と `web_search` の
  引用先がプールの内容を決めるため、optimizer 間の差はプール構成に強く依存する。
- **`web_search` の有無・揺れの影響**。スキャンでは `cbx 成分` に外部 URL 1 件、
  `cbx 指定薬物` に 2 件の引用があったが、実行時はどちらも引用 0 件になって
  スキップされた。`cbx とは 大麻` は 2 件の取得を試みて HTTP 403 / 406 で失敗した。
  固定プールは web_search の回答注釈から作るため、回答に引用されないページは
  候補にならず、同じクエリでも実行ごとにプールが変わる（§5.5 の非決定性）。
- **切り詰めの影響**。対象記事は 20,181 文字を先頭 6,000 文字に切り詰めており、
  記事後半の見出し・FAQ はプールに入っていない。競合の一部（CoinMarketCap の
  CropBytes ページ 7,504 文字）も 6,000 文字に切り詰めた。切り詰めは全ソースに
  同じ上限で適用し、元の文字数と保持文字数を記録している（`results.jsonl`）。
- **回答生成と評価**。回答は既存の `### Source N:` プロンプトで生成し、回答本文は
  保存せず文字数・SHA-256・引用のみを記録した。引用抽出は
  `benchmarks/evaluators/citation.py`、`pawc` は paper モード
  （`pos_index_base = 0`、`word_count_definition = all_tokens`）。
- **費用**。0.169957 USD は `configs/pricing.yaml` のトークン単価のみの概算で、
  web_search ツール呼び出しの追加課金とページ取得の通信費は含まない。
  予算は 10 USD 上限に対し、回答生成前の見積 0.324645 USD（累積 0.092660 +
  回答フェーズ 0.231985）で判定し、実測 0.169957 USD で完了した。
- **再利用とキャッシュ**。LLM 呼び出し（最適化・回答生成）は `CachedLLMClient` を
  使い、再実行時はキャッシュで費用を抑えられる。web_search とページ取得は
  キャッシュしないため、再実行のたびにプールは再取得になる。キャッシュファイルは
  `experiments/.cache/llm_cache.jsonl`（`.gitignore` 対象）にあり、取得ページ本文を
  含むプロンプトが入り得る。
- **再現手順**。設定検証のみ:
  `uv run python benchmarks/live/pool_runner.py --config configs/live-cbx-pool.yaml --dry-run`。
  実測: `.env` の
  `OPENAI_API_KEY` を環境変数で渡して実行する（キーの値はログ・文書・
  結果に書かない）。`--dry-run` は API を呼ばず、`experiments/` にも
  ファイルを作らない。
- **残る課題**。切り詰め上限（6,000 文字）とクエリ選択規則は固定値であり、
  対象記事後半の検証やクエリ数・n の増加、取得失敗時の代替候補の補充は今後の
  課題。本比較は未公開ページでの同一記事状態の計測であり、公開後の前後比較
  （§4.5）とは別物である。

---

## 8. 未確定・後続 issue

| issue | 内容 |
|---|---|
| #2 | OpenAI `web_search` クライアント（実 GSE 回答の取得、引用 URL と検索クエリの抽出） |
| #3 | ライブ引用計測ランナーと CBX ベースライン計測（結果は §6） |
| #4 | CBX 記事での固定プール GEO 比較（結果は §7） |
| #5 | 公開後の効果測定手順と QI-GEO 接続設計 |
| #6 | ドキュメント整備（`README.md` §13 への掲載を含む）と完了確認 |

未確定事項:

- 1 クエリあたりの n（サンプル数）と総費用の上限は #2・#3 で決める。
- 引用位置の集計は、引用が無い回答を母数から除く方針（§3）で始める。
  回答がすべて引用なしの場合は欠損として報告する。
- 本文抽出の除外規則は 2026-12-20 時点のサイト HTML に合わせたものである。
  サイトのマークアップが変わったら `_NON_CONTENT_CLASSES` を見直す。
