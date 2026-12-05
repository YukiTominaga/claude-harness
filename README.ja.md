# claude-harness

[English](README.md) | 日本語

Claude Code のプラグインマーケットプレイスで、収録しているプラグインは
**[crystal-harness](crystal-harness/)** の1つです。長時間かかるアプリケーション開発向けの
マルチエージェント・ハーネスで、1行のプロダクトのアイデアから、独立した採点を通過した
アプリケーションまでを作ります。planner が仕様を書き、generator が実装し、それとは別の
evaluator が動いているアプリを実際に操作して合否を判定します。

```
/plugin marketplace add YukiTominaga/claude-harness
/plugin install crystal-harness@crystal-harness

/crystal-harness:init
/crystal-harness:plan a pomodoro timer with session history
/crystal-harness:build
```

`/crystal-harness:plan` から `/crystal-harness:build` までが1つの **plan**(開発の単位)です。plan が
完了したあとの次の機能は、同じリポジトリでもう一度 `/crystal-harness:plan <アイデア>` を実行して
始めます。plan ごとに `.harness/plans/NN-<slug>/` があり、その plan の仕様、スプリント、final
assessment、backlog、issue の記録、コストがそこにまとまります。

`/crystal-harness:loop` は、plan を GitHub issue から始めます。あなたが `harness:approved` のラベルを
付けた issue が、それぞれ専用の git worktree の中で、専用のヘッドレスの Claude Code セッションによって
plan としてビルドされ、draft の pull request になって戻ってきます。最大5件を同時に、GitHub の issue
依存関係が示す順序で進めます。ほかの issue に blocked by とされた issue は、相手の pull request が
マージされるまで待ちます。ラベルが、通常は仕様が待つ承認の代わりになり、blocked になった plan が
止めるのはその issue とそれに依存する issue だけで、繰り返しは Claude Code の `/loop` に任せます。

インストール方法、設定、採点ルーブリック、検証モード、再開手順、モデルの進化に合わせて
外していく部品といった詳細は [`crystal-harness/README.ja.md`](crystal-harness/README.ja.md)(英語版は [`README.md`](crystal-harness/README.md))
にあります。このページは全体の見取り図です。

## 仕組み

誰が何をして、誰がどの成果物を読み、誰が判断するのかをまとめています。各図の詳細
(ループの各ステップ、ルーブリック、書き込み権限を強制する hook)は
[`crystal-harness/README.ja.md`](crystal-harness/README.ja.md) を参照してください。

### 登場人物

```mermaid
flowchart TB
    human(["👤 人間"])

    subgraph session["あなたの Claude Code セッション(モデルはセッションの設定に従う)"]
        orch["<b>オーケストレーター</b><br/>/crystal-harness:* コマンド<br/>フェーズを進め、エージェントを起動し、<br/>state.json · handoff.md · journal.md を管理"]
    end

    subgraph agents["サブエージェント — 毎回新しく1体ずつ起動、コンテキストは共有しない"]
        planner["<b>harness-planner</b><br/>claude-opus-5-5 · effort high"]
        gen["<b>harness-generator</b><br/>claude-opus-5-5 · effort xhigh"]
        evalr["<b>harness-evaluator</b><br/>claude-opus-5-5 · effort high"]
    end

    subgraph det["決定的なコード — モデルも判断もなし"]
        vc["validate_contract.py"]
        vv["validate_verdict.py"]
        mv["merge_verdicts.py"]
        tc["test_changes.py"]
        tb["team_build.py<br/>(also a PreToolUse hook)"]
        rl["rules.py"]
        bl["backlog.py"]
        ri["reported_issues.py"]
        led["ledger.py<br/>(SubagentStop hook)"]
        guard["guard_harness_artifacts.py<br/>(PreToolUse hook)"]
        inject["inject_harness_context.py<br/>(SessionStart hook)"]
    end

    subgraph ext["外部プラグイン / サーバー"]
        pw["Playwright MCP<br/>@playwright/mcp — .mcp.json に同梱"]
        codex["codex plugin<br/>openai/codex-plugin-cc — 任意<br/>Claude 以外のモデル、codex_review.py 経由"]
    end

    human -- "config・spec・backlog の項目を承認、<br/>欠陥を報告、ブロックを解除" --> orch
    orch -- 起動 --> planner & gen & evalr
    orch -- 実行 --> vc & vv & mv & tc & tb & rl & bl & ri
    orch -- "codex_review.py を実行" --> codex
    evalr -- "UI を操作<br/>(browserVerification: true)" --> pw
    guard -. "各エージェントの担当外への<br/>書き込みをブロック" .-> gen & evalr
    led -. "各エージェントの transcript を集計し<br/>ledger.jsonl に記録" .-> planner & gen & evalr
```

| 役割 | 動くモデル | ツール | 書くもの | 絶対にしないこと |
| --- | --- | --- | --- | --- |
| **オーケストレーター** | メインセッション(モデル固定なし) | `Agent`, `Read`, `Write`, `Bash` など | `state.json`, `handoff.md`, `journal.md`, 成果物の git commit | アプリのコードを書く、採点する、`codex-review.md` を読む・中継する |
| **harness-planner** | `claude-opus-5-5`, `high` | Read, Grep, Glob, Write, WebSearch, WebFetch | `spec.md` のみ(計画時と、承認済みの backlog の項目を書き込むとき) | 雛形生成、インストール、コードを書く |
| **harness-generator** | `claude-opus-5-5`, `xhigh` | 上記 + Edit, Bash, Skill, TodoWrite | `contract.md`(草案・修正)、アプリのコードと commit、`build-notes.md`、`proposals/generator.json`(仕様の抜け) | `qa.md`・`verdict.json`・`screenshots/`・`codex-review.md`・backlog・報告された不具合を書く、実装後に受け入れ基準を書き換える |
| **harness-evaluator** | `claude-opus-5-5`, `high` | Read, Grep, Glob, Write, Bash, Skill, Playwright MCP — **Edit はなし** | contract のレビュー欄、`qa.md`, `verdict.json`, `screenshots/`, `proposals/evaluator.json`(仕様の抜け) | `.harness/` の外に書く、`codex-review.md`、backlog、報告された不具合を書く |
| **codex レビュー** | Codex CLI 側で設定されたモデル(このプラグインでは指定しない) | — | `codex-review.md`(`codex_review.py` 経由) | ラウンドの合否を決める。あくまで判断材料であって判定ではない |

各役割が読み込む skill は、`harness-protocol`(`.harness/` を触る全員)、`sprint-contract`
(contract を書く generator とレビューする evaluator)、`qa-rubric`(evaluator)です。

### 誰が何を作り、誰がそれを使うか

スプリントの1ラウンド(実装して、採点する)の流れです。矢印はファイルの受け渡しで、
各エージェントのラベルはそのエージェントが判断する内容です。pass なら次のスプリントへ、
最後のスプリントのあとなら final assessment へ進みます。

```mermaid
flowchart LR
    idea(["1行のアイデア"]) --> planner
    planner["harness-planner<br/><i>判断: スコープ</i>"] --> spec[/"spec.md"/]
    spec --> hgate{"👤 spec を承認"}
    hgate --> ct[/"contract.md<br/>(次の図)"/]
    ct --> gen

    gen["harness-generator<br/><i>判断: どう作るか</i>"] --> code[/"アプリのコード + commit"/]
    gen --> notes[/"build-notes.md"/]

    code --> codex["codex レビュー<br/><i>指摘を挙げる</i>"]
    codex --> cr[/"codex-review.md"/]

    spec & ct & code & notes & cr --> evalr["harness-evaluator<br/><i>判断: pass / fail</i>"]
    evalr --> qa[/"qa.md"/]
    evalr --> vj[/"verdict.json"/]

    vj --> vv{"validate_verdict.py<br/>この pass は許されるか?"}
    vv -- "違反あり → 1回だけ差し戻し" --> evalr
    vv -- 妥当 --> branch{"オーケストレーター<br/>overall は?"}
    branch -- "pass" --> next(["次のスプリントへ。最後のスプリントのあとは<br/>final assessment へ"])
    branch -- "fail → blocking issue だけ修正" --> gen
    branch -- "停止ルールに該当" --> blocked(["👤 phase: blocked"])
```

run 全体の流れです。各スプリントの実装の前に contract の合意が入り、上のループを
スプリントごとに回し、最後に仕様全体に対する final assessment を行って run が終わります。
その間に承認した backlog の項目は待ちます。もう一度 `/crystal-harness:build` を実行すると、作る項目に
ついては仕様が増えて run がスプリントに戻り、今のビルドがすでにしていることを書くだけの項目については
仕様に書き込むだけで終わります。
run が完了したあとであなたが欠陥を報告すると、スプリントを挟まずに、pass した final assessment を再開します。

```mermaid
flowchart LR
    spec[/"spec.md"/] --> g1["generator<br/>contract を起草"]
    g1 --> c[/"contract.md"/]
    c --> vc{"validate_contract.py<br/>基準 20 個以下、スコープ 3〜7 項目"}
    vc -- "違反あり → 1回修正" --> g1
    vc -- OK --> er["evaluator<br/>contract をレビュー"]
    er -- "accepted /<br/>accepted-with-amendments" --> g2["generator<br/>スプリントを実装"]
    er -- "changes-requested<br/>(最大2ラウンド)" --> g1
    g2 --> loop["codex → evaluator の QA →<br/>検証 → pass / 修正"]
    loop -- "pass、次のスプリントへ" --> g1
    loop -- "feature ordering を消化" --> final["final assessment<br/>evaluator が spec.md から SPEC-n を導出"]
    final -- "fail → blocking issue を修正して<br/>再評価" --> final
    final -- "pass" --> done(["phase: done"])
    done -- "人間がもう一度 build を実行、<br/>承認済みの backlog の項目あり:<br/>planner が仕様を改訂" --> spec
    done -- "人間が欠陥を報告:<br/>修正1回、再チェック1回" --> final
```

ループの横に、もう2つ部品があります。4つ目のエージェント `harness-investigator` は、任意の
`diagnose` workflow だけが使います。この workflow は、blocking issue が戻ってきた理由を、generator が
もう一度試す前に突き止めます。`rules.py` は、このプロジェクトの evaluator が学んだこと(issue の記録と、
人間が承認したルール)を保持し、後のラウンドはそのルールに照らして確認されます。

3つ目が **backlog**(仕様にまだ書かれていない要件の一覧)です。入るのは、run の途中や完了後にあなたが
`/crystal-harness:backlog` で追加する要件と、エージェントが実装中や採点中に提案する仕様の抜けです。
エージェントの提案は、あなたが承認したものだけが仕様に入ります。自分の仕様に書き足せるエージェントは、
自分の目標を自分で決めていることになるからです。承認には3通りあります。作る、あとに回して保留する、
今のビルドがすでにしていることを書くだけにする、の3つです。書くだけなら、コストは planner 1回分で、
スプリントは回りません。承認済みの項目は、スプリントの境目で planner が
`spec.md` に書き込み、仕様が各項目を名指ししているかを `backlog.py` が確認します。そのあと、後のスプリントが
作る項目を実装してから、pass した final assessment に対する再チェックとしてプロダクトを評価します。進行中のスプリントが変更されることはありません。

4つ目は、プロダクトを使って**あなた自身が見つけた欠陥**のためのもので、`/crystal-harness:issue` で
報告します。欠陥は backlog の項目ではありません。どうなるべきかは仕様がすでに述べているので、仕様は
変わらず、計画も contract も作りません。`reported_issues.py` が報告をあなたの言葉のまま保持し、open の
ものを次のビルド(スプリントの最初のビルド、または final のラウンド)に渡します。generator はそれらを
直すよう指示され、そのラウンドの evaluator は1件ずつ答えなければなりません。答えは、直っている、
まだ残っている(blocking issue になり、ラウンドは fail)、あなたに差し戻す、のいずれかです。差し戻すのは、
仕様どおりの振る舞いである、何を指しているのか分からない、その検証モードでは試せない、という場合です。
報告を解決済みにするのは evaluator の `fixed` だけで、それをするコマンドはありません。

`teamBuild: true` にすると、スプリントの最初のビルドを担当する generator 1体が、同時に動く
最大3体の `builder-<名前>` の teammate に置き換わります。各 builder は guard によって、検査済みの分担表が
割り当てたパスだけに書き込めます。`team_build.py` が分担表の検査、builder ごとのコミット、
後始末の確認を行います。fail 後の修正は、今までどおり generator 1体が担当します。

`parallelEvaluation: true` にすると、上の図で1体だった evaluator が、観点(`tests`、`api`、`code`、
ブラウザが有効なら `screen`)ごとの evaluator に置き換わり、プラグインの `evaluate` workflow が
それらを実行します。`merge_verdicts.py` が各観点のファイルからラウンドの `verdict.json` を作り
(観点が欠けていれば verdict は作りません)、ループの残りは変わりません。

### 誰が何を判断するか

| 判断 | 担当 | 根拠 | 結果 |
| --- | --- | --- | --- |
| コマンド・URL・データベース | オーケストレーター(`init`)が検出し、**人間が確認** | `package.json`、lockfile、フレームワークや ORM の設定 | `config.json`。曖昧なときは推測せず質問する |
| プロダクトの範囲 | harness-planner が書き、**人間が承認** | アイデアとドメイン知識 | `spec.md`: 画面、feature ordering、やらないこと、未解決の問い |
| 計画のあとで仕様に何を入れるか | **人間**(`/crystal-harness:backlog`)。書き込むのは harness-planner | 人間自身の要件、またはエージェントの提案とその証拠 | backlog の項目の承認または却下。承認された項目は、次のスプリントの contract を作る前に `spec.md` に入り、仕様がその項目を名指ししているかを `backlog.py` が確認する |
| contract の形式が正しいか | `validate_contract.py` | 基準数の上限、スコープの項目数、ID の重複 | OK / 1回修正 / エスカレーション |
| contract はテスト可能で、作る価値があるか | harness-evaluator | `sprint-contract` の5つのレビュー観点 | `accepted` · `accepted-with-amendments` · `changes-requested` |
| どう実装するか | harness-generator | contract または spec、前回の blocking issue | コード、commit、`build-notes.md`(完了 / 部分的 / 未着手) |
| codex の指摘は本物か | harness-evaluator | コードを読んで確認 | `qa.md` に採用・却下を記録。確認できない指摘は blocking にならない |
| そのラウンドは合格か | harness-evaluator | アプリを実際に動かす(テスト、API、データストア、有効ならブラウザ)。ルーブリックの6観点を閾値と比較 | `verdict.json`: `pass` / `fail`、スコア、再現手順と原因付きの blocking issue、`verificationMode` |
| その `pass` は許されるか | `validate_verdict.py` | スキーマ、閾値、モードごとのルール(`degraded` は絶対に pass にならない、headless は何かを実行している必要がある) | 妥当 / 1回差し戻し |
| 人間が見つけたものは欠陥か、それは直ったか | **人間**が報告する(`/crystal-harness:issue`)。答えるのは harness-evaluator で、generator でもコマンドでもない | 人間自身の言葉と、evaluator がその振る舞いをプロダクト上で実際に試し、`spec.md` と照らした結果 | `fixed` → 解決済み · `present` → blocking issue になり、ラウンドは fail · `returned` → 人間に差し戻し(仕様どおりの振る舞いである、何を指しているのか分からない、このモードでは試せない、のいずれか)。渡された報告を1件でも漏らした verdict と、`present` の報告が残ったままの pass は、`validate_verdict.py` が却下する |
| 続けるか、修正するか、止めるか | オーケストレーター | verdict と `state.json` 内のカウンタ | 次のスプリント · blocking issue だけ修正 · `blocked`(修正回数の上限、同じ issue の3回再発、`degraded` の2回連続、ラウンド上限のいずれか) |
| ブロック後に再開するか | **人間** | `blockedReason` と直近の blocking issue | 解除(journal に記録)するか、しないか |

3つの図すべてに共通する性質が2つあります。1つは、**作ったエージェント自身が合否を
決めることはない**こと。もう1つは、**モデルが下した判断は、コードで検証できる範囲では
必ずコードで検証してから、オーケストレーターが次の行動に移る**ことです。
