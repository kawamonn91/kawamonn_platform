# kawamonn_platform（UoA Online ストレージ・SSH 端末）— 開発の共通の決まり

公開リポジトリ。`CLAUDE.md`・`GEMINI.md` はこのファイルを読み込む。

## ブランチ・PR・自動マージ

- **main へ直接 push しない**。必ず最新の `origin/main` から作業ブランチを切り、PR を作る。
- **CI（`build`）と PR 本文の形（`pr-format`）の両方が通ると、`auto-merge.yml` が自動で `main` にマージする**（下書き PR・fork は対象外）。マージを待ちたいときは下書き（Draft）で作る。
- PR の題名・本文・コミットメッセージは日本語で書く。

## PR の本文（決まった形）

`.github/pull_request_template.md` に沿って、次の 5 見出しをこの順に書く。出す前に手元で `PR_TITLE='…' PR_BODY="$(cat 本文.md)" python .github/scripts/pr-format.py` で確かめる。

```markdown
## Jira
- https://kawamonn91.atlassian.net/browse/KC-番号

## 作業概要
- 何をしたか（箇条書きで3行まで）

## 影響範囲
- 変わる所と、反映で起きること

## 確かめたこと
- 何をどう試したか。試していないこと

## 新たに発生する可能性のあるタスク
- なし
```

- チケットが無い小さな修正は `## Jira` に「`- なし（理由）`」と書く。
- `## Jira` にリンクを書いたキーは、PR 題名・ブランチ名・コミットメッセージの先頭にも書く（関係のないキーは本文・題名に書かない）。
- **改善リスト（`followups.yml`）**: 「新たに発生する可能性のあるタスク」の箇条書き（`なし` 以外）は、マージ後に Jira（`KC`）のエピック **`KC-8`（UoA Online ストレージ・SSH）** 配下へ「改善候補」タスクとして自動登録される。
- **チケットの状態（`jira-status.yml`）**: `KC-番号` の入った PR を開くと「進行中」、マージすると「完了」へ自動遷移する（手動は `gh workflow run jira-status.yml -f keys=KC-番号 -f status=進行中`）。

## 守ること

- **公開リポジトリのため、内部情報（自宅サーバーの構成・IP・トンネル ID・`.env`・秘密鍵・個人情報）を絶対にコミットしない**。
- PR ごとにテストの過不足を点検し、必要なテストを同じ PR で追加・更新する。
- GitHub Actions のアクションはコミット SHA で固定する。
