# 配布用スキル（ユーザーの AI エージェント向け）

このディレクトリのスキルは、QI-GEO を実際に試したいユーザーの AI エージェントに
渡すためのもの。各サブディレクトリの `SKILL.md` は Agent Skills 形式（YAML
frontmatter の `name` と `description`）。

| スキル | 内容 |
|---|---|
| `qigeo-page-review/SKILL.md` | ユーザーのページを `benchmarks/live/page_report.py` で評価し、結果を説明して、ユーザーのフィードバックを `experiments/user_feedback/<feedback_id>.yaml` に記入・検査する |

## 使い方

- **リポジトリを扱えるエージェントに渡す**: このリポジトリの `skills/qigeo-page-review/SKILL.md`
  を、そのエージェントのスキルディレクトリ（例: `~/.agents/skills/qigeo-page-review/SKILL.md`）
  にコピーするか、ファイルを直接渡す。
- **ユーザーへの依頼テンプレート**:

  > `skills/qigeo-page-review/SKILL.md` のスキルに従って、私のページ `<URL>` を評価し、
  > 結果を説明して、フィードバックシートを記入・検査してください。

- 前提: Python 3.12・`uv`・`OPENAI_API_KEY`（環境変数）・公開リポジトリの clone
  （スキル本文の手順 1 に記載）。API 利用の費用は実行前に確認する（`--optimize` だけなら
  約 0.05〜0.13 USD、`--live --force-search` を足すと 追加 約 0.1〜0.2 USD、既定の上限 0.5 USD）。
- フィードバックの形式とルールは `docs/user-feedback.md`、ツールの説明は
  `benchmarks/live/page_report.py` と `docs/cli-guide.md`。
