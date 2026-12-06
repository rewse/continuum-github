# urgent の通知に要約を出す

## 意図

urgent な finding の issue は、本文の 1 行目に `mention`（例: `@example-user`）だけを置いている。GitHub モバイルアプリの通知は本文の 1 行目しか表示しないので、通知には `@example-user` しか出ず、何の finding か分からない。

Summary を本文の先頭に移すだけでは直らない。sync は Summary なしで issue を作り、Summary は後の `sections` ステップが本文を書き換えて入れる。mention の通知は作成時に飛ぶが、本文の書き換えでは飛ばないので、作成時の 1 行目は表のヘッダー `| Field | Value |` になる。

そこで mention を本文から外し、Summary を書いた時点で `@example-user <Summary>` のコメントを付ける。通知の 1 行目に要約が出る。あわせて、issue を開いたときにも要約が先頭に来るように本文の並びを変える。

## ゴールと非ゴール

- ゴール: 作成時に urgent な issue の通知で、1 行目に Summary が出る。
- ゴール: Summary を書けないときも、urgent な issue の通知が 1 回は飛ぶ。
- ゴール: 本文の先頭に Summary の本文を見出しなしで置き、その下に Why it matters、Risk if left unresolved、表、Details の順で並べる。
- ゴール: 週次レポートが新旧どちらの形式の本文からも Summary を取り出せる。
- 非ゴール: 後から urgent になった issue と、urgent のまま再オープンされた issue のコメント（`<mention> This finding is now urgent.`）の文面。1 行目に文があり、通知でも読めるので変えない。
- 非ゴール: 既存 issue の本文の書き換え。旧形式の本文は、次に `sections` が書き直すまでそのまま残る。
- アンチゴール: 同じ issue に mention のコメントが繰り返し付くこと。Bedrock がオフのとき、または毎回失敗するときに urgent の通知が 1 回も飛ばないこと。ワークフローのログに finding の内容が出ること。

## アプローチ

- A. 本文の並びだけ変える: issue を開いたときは読みやすくなるが、作成時の通知の 1 行目は表のヘッダーのままになる。
- B. A に加えて、urgent の mention を本文からコメントに移す（採用）: Summary を書いた時点で `<mention> <Summary>` をコメントする。通知に要約が出るのはこの案だけである。
- C. 作成時の本文の 1 行目を固定の文（種別とリポジトリ）にする: 実装は最小だが、通知に出るのは種別とリポジトリだけである。

ユーザーが B を選んだ。

## 設計

### 本文

`issue_body` は mention を本文に入れない。`mention` 引数と `add_mention` はなくす。sync が後から urgent になった issue の本文に mention を足す処理（`sync._body` の `add_mention`）もなくす。

Summary があるときの本文は次の順にする。

```text
<Summary の本文>

<!-- continuum-summary-end -->

## Why it matters

...

## Risk if left unresolved

...

| Field | Value |
|---|---|
...

<details><summary>Details from Continuum</summary>
...
</details>

<状態マーカー>
```

Summary がないときは表から始まる。Summary の本文は今と同じく `escape_text` を通すので `<` が `&lt;` になり、モデルの文が終わりの印を偽装することはない。

`extract_section(body, "Summary")` は、本文に終わりの印があれば先頭から印までを返す。印がなければ今と同じく `## Summary` の見出しを探すので、旧形式の本文も読める。`_SECTION_HEADINGS` から `Summary` を外す。

`replace_severity` は、終わりの印があれば、Details の開きタグより前で最後の `| Severity |` 行を書き換える。新形式では表がモデルの文より後ろで Details の直前にあるので、モデルの文に同じ形の行があっても表の行だけが書き換わる。印がなければ今と同じく最初の行を書き換える。旧形式の本文と Summary のない本文は、どちらも表がモデルの文より前にある。

フォールバックの注記（`_Bedrock could not write the Summary, Why it matters, and Risk if left unresolved sections ..._`）の文面は変えない。

### mention のコメント

状態に `pending_mention: bool = False` を足す。この印が立っている issue は、作成時に urgent で、mention のコメントがまだ付いていない。旧い状態マーカーにはこのキーがないので False と読まれ、既存の issue にはコメントが付かない。

- 作成時（`sync._create`）: urgent で mention が空でないとき、`pending_mention=True` で作る。Bedrock がオフなら、作成直後に `<mention> This finding is urgent.` をコメントし、`pending_mention=False` にした本文に書き換える。sync が Bedrock のオンとオフを知れるように、`sync/action.yml` の Sync findings ステップに `BEDROCK_MODEL_ID` を渡し、`run_sync` と `plan_sync` に引数を足す。
- Bedrock がオフの sync（`reconcile`）: 開いていて `pending_mention` が立っている issue に `<mention> This finding is urgent.` をコメントし、`pending_mention=False` にする。作成直後のコメントが失敗した issue は、これで次の sync が通知する。
- `sections` が Summary を書けたとき: `pending_mention` が立っていて今も urgent なら、本文の書き換えの前に `<mention> <Summary>` をコメントする。Summary の本文は本文と同じく `escape_text` を通す。そのうえで `pending_mention=False` にした状態で本文を書き換える。
- `sections` が失敗したとき（`Failure`）: `pending_mention` が立っていて今も urgent なら、`<mention> This finding is urgent.` をコメントし、`pending_mention=False` にした状態でフォールバックの本文を書く。フォールバックの本文を書き直すのは今は注記の理由が変わったときだけだが、`pending_mention` を下ろすときは理由が同じでも書き直す。
- `sections` が詳細を読めなかったとき（`detection is None`）: 今と同じく何もせず、次の実行に回す。
- 後から urgent になったときと、urgent のまま再オープンしたとき（`reconcile`）: 今のコメントを付け、`pending_mention=False` にする。
- urgent でなくなったとき: `pending_mention=False` にする。

コメントを先に付けて本文を後で書き換えるので、本文の書き換えが失敗すると次の実行でもう一度コメントが付く。本文の書き換えが続けて失敗することはまれなので、これは受け入れる。逆の順にすると、コメントが失敗したときに通知が 1 回も飛ばない。

### ドキュメント

README の `mention` 入力の説明と urgent の段落、`docs/setup.md` の `MENTION` の説明を、本文の先頭ではなくコメントで mention するように直す。

## 実装者に任せること

- 終わりの印の文字列と定数名、補助関数の分け方。
- `run_sync` に足す引数の名前と型。
- `fill_sections` で、作成時に `pending_mention` を立てたが `mention` が空になった（設定が変わった）場合は、コメントせずに印を下ろす（実装者判断）。
