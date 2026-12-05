# 状態ラベルを Issue ステータスに置き換える設計

## 目的

finding の Issue の状態は、いま `new`、`wip`、`pending` の3つのラベルで表している。GitHub に Issue ステータス（2026-11-23 からパブリックプレビュー）が入り、Issue のヘッダー、一覧のアイコン、リポジトリボードで状態を見られるようになった。状態ラベルをこのステータスに置き換えて、ラベルは重大度、ソース、対象、`urgent` だけに戻す。

## ステータスの仕様（GitHub 側）

- ステータスは固定の7つで、追加はできない。Backlog（`backlog`）、Todo（`planned`）、In progress（`started`）、In review（`started`）は open の Issue に、Done（`completed`）、Not planned（`not_planned`）、Duplicate（`duplicate`）は closed の Issue に付く。
- REST の Issue 作成と更新で `status` パラメータにステータス名を渡して設定する。Duplicate には `duplicate_issue_id`（重複先 Issue の ID）が要る。Issue の応答には `status` オブジェクト（`id`、`name`、`category`）が入り、ステータスがないときは `null` になる。`GET /repos/{owner}/{repo}/planning-statuses` でリポジトリのステータス一覧を取れる。
- ステータスを照合するときは `id` か `category` を使い、`name` は使わない（名前は変わりうる）。
- 新しい Issue と再オープンした Issue は Backlog になる。クローズすると理由に合ったステータス（completed は Done、not_planned は Not planned、duplicate は Duplicate）になる。機能が入る前からある Issue は、誰かが設定するかクローズや再オープンが起きるまでステータスが `null` のまま。
- GitHub は自動でもステータスを進める。担当者を割り当てると Todo になり、同じリポジトリか公開リポジトリの PR をリンクすると In progress か In review になる。リンクした PR がすべてレビューから外れると、In review は In progress に戻る。
- `GITHUB_TOKEN` に `issues: write` があればワークフローから設定できる。プレビューに参加していないアカウントでは、`status` パラメータは無視される。

## 目標

- sync が付けていた状態ラベルをステータスに置き換える。`new` は Backlog、`wip` は In progress、`pending` は In review にする。
- `pending` で In review にする前のステータスを覚えておき、再検出されたらそこに戻す。いまは `wip` の Issue が pending になると `wip` が外れ、再検出で `new` に戻ってしまう。
- 既存の Issue を sync が移行する。open の Issue は状態ラベルからステータスを決め、ステータスのない closed の Issue はクローズの理由からステータスを決める。そのあと状態ラベルを外す。
- 週次レポートは、finding の行に状態ラベルでなくステータスを表示する。
- `setup labels` は状態ラベルを作らない。

## 目標外

- Todo と In review を owner の操作の意味で使うこと。Todo は sync が触らず、owner が自由に使う。
- GitHub Projects との同期。
- 既存の状態ラベル自体（リポジトリのラベル定義）の削除。移行を確認したあとに利用者が `gh label delete` などで消す。README に手順を書く。
- 週次レポートの Issue のステータス。新しい Issue は Backlog になり、前週の Issue はクローズで Done になる。

## 失敗とみなすこと

- owner が設定したステータスを sync が上書きすること。例外は、sync 自身が In review にした Issue を再検出で戻す場合と、sync がクローズ、再オープンする場合だけ。
- プレビューに参加していないリポジトリで、ステータスが黙って無視され、状態がどこにも残らなくなること。

## 方針の比較

`pending` の扱いは3案を比べた。

| 案 | 内容 | 判断 |
|---|---|---|
| `pending` だけラベルで残す | ステータスは作業の進み、ラベルはスキャン結果と分ける | ラベルが残り、置き換えが半端になる |
| `pending` を In review にする | 未検出を「修正済みで確認待ち」とみなす | 採用。直したあとに未検出になるのが普通で、意味が合う |
| `pending` をやめる | 状態はマーカーの `misses` だけで持つ | 一覧とレポートから消えかけの Issue が見えなくなる |

In review は PR のリンクでも自動で付くが、修正の PR はたいてい別のリポジトリにあり、自動遷移はほとんど起きない。起きても、クローズの判断はマーカーの `misses` だけで決まるので、自動クローズは誤らない。In review の Issue が同時に作業中であることは表せないが、直したから見えなくなったとみなせば困らない。

## 設計

### ステータスの決め方

| 出来事 | ステータス | 設定する主体 |
|---|---|---|
| Issue の作成 | Backlog | sync（作成時に `status` を渡す） |
| 作業開始 | In progress | owner |
| 完了したスキャンで1回目の未検出 | In review | sync |
| In review の Issue の再検出 | In review にする前のステータス | sync |
| 2回連続の未検出 | Done（completed でクローズ） | sync |
| 取り下げ | Not planned（not_planned でクローズ） | sync |
| 再オープン | Backlog | sync（`status: Backlog` で再オープン） |
| owner のクローズ | クローズの理由のとおり | GitHub |

- マーカー `IssueState` に `pending_from`（`str | None`）を足す。sync が In review にするとき、その直前のステータス名を入れる。マーカーの読み書きは既存の欄と同じ形で、`pending_from` のない古いマーカーも読める。
- 再検出のとき、ステータスがまだ In review で `pending_from` があれば、`pending_from` のステータスに戻して `pending_from` を消す。owner が途中でステータスを変えていたら（In review 以外）、そのままにして `pending_from` だけ消す。
- `pending_from` がないのに In review の Issue（owner か GitHub の自動遷移が付けたもの）は、未検出でも再検出でもステータスを変えない。1回目の未検出では `misses` だけ数え、ステータスは In review のまま `pending_from` を入れない。
- 1回目の未検出で、ステータスがすでに In review 以外なら、いまのステータスを `pending_from` に入れて In review にする。
- クローズと再オープンで `pending_from` を消す。
- 移行前の Issue は状態ラベルで読む。`wip` ラベルは In progress、`pending` ラベルは In review（`pending_from` は Backlog）、`new` ラベルは Backlog とみなす。

### 既存 Issue の移行

sync は毎回、自分が作った Issue（`github-actions[bot]` が作り、正しいマーカーがあるもの）を対象に、計画の前にこの移行を行う。冪等で、移行が済んだ Issue には何もしない。

- open の Issue に状態ラベルがあれば、状態ラベルを外す。ステータスが `null` か Backlog のときだけ、上の対応でステータスを決めて設定する。`pending` ラベルなら `pending_from` を Backlog にする。ラベルが複数あるときは `wip`、`pending`、`new` の順に優先する（レポートの既存の優先順と同じ）。GitHub は既存の open の Issue をすでに Backlog にしていることがあるので、`null` だけを条件にはできない。Backlog 以外のステータスは、機能が入ってから owner か GitHub の自動遷移が付けたものなので、ラベルより優先する（設計者の判断）。
- closed の Issue でステータスが `null` なら、`state_reason` からステータスを決める。completed は Done、not_planned は Not planned、duplicate は Duplicate。Duplicate の重複先は既存の `duplicate_canonical` で番号を取り、その Issue の `id` を `duplicate_issue_id` に渡す。重複先がわからない Issue はステータスを付けない。
- closed の Issue に状態ラベルが残っていれば外す。
- 移行は計画と同じ実行の中で、計画より先に GitHub に書く。移行で変えた Issue を計画が古い値で上書きしないよう、計画は移行後の値を読む。

### プレビュー未参加のリポジトリ

ラベルへのフォールバックは持たず、ステータスが使えない環境では失敗させる（利用者の判断）。状態ラベルを扱うコードはすべて消す。

- sync と report は実行のはじめに `planning-statuses` を読む。読めないか、Backlog、In progress、In review のどれかが名前で引けなければ、その旨だけをログに書いて失敗する（終了コードは0以外）。
- `status` は、使えない環境では黙って無視される。そのため sync は、作成と更新の応答に入る `status` が指定したものと同じかを確かめる。違えばその Issue を `failed` として数え、実行を失敗させる。

### 週次レポート

- finding の行のタグを、状態ラベルからステータス名に変える（例 `[In progress] [high] [pentest]`）。
- 行の並び順（重大度、次に Issue 番号）は変えない。いまの `_STATUS_ORDER` はタグに出すラベルを選ぶためだけのもので、Issue のステータスは1つなので不要になる。ステータスが `null` の Issue はタグを空にする（設計者の判断）。

### 集計とログ

`SyncCounts.pending` は、この実行で In review にした Issue の数にする。移行した Issue の数を `migrated` として足し、CLI のログには数だけを出す。

### setup とドキュメント

- `setup labels` の定義から `new`、`wip`、`pending` を外す。
- README の「Handling an issue」と「Issue states and labels」を、ステータスで書き直す。状態遷移図もステータスにする。古い状態ラベルを移行後に消す手順を書く。
- docs/setup.md に、Issue ステータスがリポジトリで使えることを前提条件として書く。

### リリース

状態ラベルを読む利用者のワークフローや検索が壊れるので、破壊的変更として minor を上げる（0.x）。リリースノートは件名だけを載せるので、件名で破壊的変更だとわかるように書く。

## 実装者に任せること

- `pending_from` の型と、ステータス名と `id` の対応の持ち方。In progress と In review は同じ `started` カテゴリで、名前以外に区別する手がかりがない。また REST の書き込みは名前でしか指定できない。そこで、実行のはじめに `planning-statuses` を名前で一度だけ引いて Backlog、In progress、In review の `id` を決め、以後の照合はその `id` で行う（設計者の判断）。GitHub がこの3つの名前を変えたら、引けなかったものとして実行を失敗させる。
- `GitHubLike` と `GitHub` クライアントの変更の形（`create_issue` と `update_issue` に `status` と `duplicate_issue_id` を足すなど）。
- `create_issue` はいまラベルが付いたことを確かめている。ステータスの確認（上記）をそこに足すか、別にするか。
- テストの構成。既存の偽 GitHub にステータスを足して、上の表の遷移と移行を網羅する。
