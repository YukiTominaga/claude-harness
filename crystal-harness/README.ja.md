# crystal-harness

[English](README.md) | 日本語

長時間かかるアプリケーション開発のためのマルチエージェント・ハーネスを、Claude Code
プラグインとしてまとめたものです。主な特徴は次の5つです。

- 作るエージェントと採点するエージェントを分ける
- 「これで良いか?」という曖昧な問いを、閾値付きのルーブリックに置き換える
- コンテキストを圧縮(compaction)せず、ファイル経由でリセットする
- 各スプリントを当て推量ではなく合意事項にする
- プロダクト全体を独立した立場で評価するまで、run を終わらせない

Anthropic の
[Harness Design for Long-Running Application Development](https://www.anthropic.com/engineering/harness-design-long-running-apps)
をモデルにしています。

## 対処する失敗パターン

| 失敗 | どう見えるか | ハーネスの対策 |
| --- | --- | --- |
| **一貫性の喪失 / コンテキスト不安** | コンテキストウィンドウが埋まるにつれ、エージェントがスコープを削って早々に切り上げる。 | 圧縮ではなくコンテキストの**リセット**。フェーズの境目ごとに `handoff.md` を書き、*新しい*エージェントがそれを引き継ぐ。会話履歴には何も依存しない。 |
| **自己評価の甘さ** | 自分の成果物を採点させると、凡庸な出来でも自信満々に褒める。 | 生成と評価は、プロンプトもツールも違い、コンテキストも共有しない別々のエージェントが担う。hook によって、この境界は努力目標ではなく構造上の制約になっている。 |
| **QA の判断が甘い** | 本物の問題を見つけても「大したことはない」と自分を納得させて承認してしまう。テストが表面的で、境界ケースを見落とす。 | 行動レベルのアンカー付きの6つの観点と閾値、20個の較正例(calibration examples)、明示的な迎合防止ルール。実際に試していない基準は `not_verified` であり、`pass` には絶対にならない。 |
| **表示だけの見かけ倒し** | どの画面も描画はされるが、実際には何も操作できない。 | **Product depth** を独立した採点観点にし、閾値を 4 にしている。メニューは開くが選んでも何も起きないコントロールは 2 点。 |
| **スコープ不足** | 1行のプロンプトから、機能が3つだけの薄いアプリができる。 | コードを書く前に planner がスコープを網羅した仕様を書く。スコープには野心的に、実装については意図的に何も書かない。 |
| **スプリントは通るのにプロダクトとしては失敗** | 10スプリントすべて pass したのに、アプリとしてまとまっていない。 | 誰とも交渉していない基準で `spec.md` 全体を採点する **final assessment**。これに pass するまで run は終わらない。 |
| **作り手と同じ先入観を持つ採点者** | 生成と評価は別エージェントでも、同じモデルファミリーが書いた diff を同じファミリーが読んでいる。 | Claude 以外のモデル(`codex` プラグイン)による各 diff の独立レビューを任意で追加できる。レビュー結果は、evaluator がコードで裏を取るべき判断材料として記録するだけで、合否のゲートには使わない。 |
| **QA が重すぎて回せない** | ラウンドのコストの大半をブラウザ検証が占めるので、なし崩しにスキップされ、スキップしたことも記録されない。 | ブラウザ検証は config のフラグで切り替え、**3つのモードとして記録**する。スキップしたラウンドは verdict にそう書かれる。検証を求められたのに実行できなかったラウンドは絶対に pass しない。 |
| **テストが自分で自分を保証する** | evaluator はプロジェクトのテストスイートを頼りにするが、それを書いたのは generator。落ちるテストを消したり skip したりしても、スイートは赤くならない。 | evaluator が動く前に、そのラウンドがテストに何をしたかをスクリプトが報告する。スイートが弱められていたら、以前の pass をスイートを根拠に持ち越すことはできず、verdict の validator がそれを強制する。 |
| **同じ欠陥がまた出る** | evaluator は毎ラウンド、それまでのラウンドを何も知らない状態で始まる。一度見逃した種類の欠陥は、また見逃しうる。 | verdict より長く残る issue の記録と、そこから作る**プロジェクトルール**。ルールは、diff から読めるトリガーの付いた具体的な確認で、人間が承認したものだけが有効になる。ラウンドの diff がトリガーに当たると evaluator に渡され、verdict が1つでも漏らすと validator が却下する。 |
| **見つけた課題が消える** | ラウンドの verdict は次のラウンドで上書きされ、誰も拾わなかった non-blocking issue は二度と話題に上らない。run が終わると、何が見つかり、それがどうなったかを誰も答えられない。 | issue の記録が、すべての issue を「どのスプリント(または final assessment)で挙がったか」とともに残し、ラウンドごとにも1行を残す。どの issue が**未解決**で、どれが後のラウンドの再確認で**解決済み**になり、どれが単に再報告されなかっただけなのかは、誰かの記憶ではなくスクリプトが答える。未解決の issue はすべて次のスプリントの contract に渡され、contract は1件ずつ「引き受ける」か「見送る」かを書かなければならない。 |
| **当て推量の修正** | 「直した」はずの blocking issue が戻ってきて、次の試みは前回の小型版になる。 | 任意で、戻ってきた issue を、コードに触る前に**診断**する。証拠の収集、互いを見ずに立てる3つの競合仮説、それぞれへの反証、決着をつける実験の順に進む。 |
| **最初に固まったままの仕様** | run の途中や完了後にあなたが思いついた要件にも、エージェントが実装中や採点中に突き当たった仕様の抜けにも、行き場がない。contract は受諾されたら変えられず、スプリントは仕様からしか切り出されず、final assessment は仕様しか採点しないから。 | **backlog**(仕様にまだ書かれていない要件の一覧)。あなたはいつでも項目を追加できる。エージェントは提案を残して自分の contract の作業を続け、その提案はあなたが承認するまでどこにも進まない。承認済みの項目は、スプリントの境目で planner が `spec.md` に書き込む。仕様が名指ししていない項目を、スクリプトは「仕様に入った」とは数えない。そこから先はスプリントが実装し、プロダクトをもう一度評価する。run が完了したあとでも同じ。 |
| **使う人にしか見えない欠陥** | プロダクトを使ってみると、仕様が約束していることが動かない。どの evaluator も捕まえておらず、それを伝える場所もない。backlog に入れれば、すでに正しい仕様を書き換えることになる。あるいは、ついでに口にしたことが、generator の言い分だけで「直った」ことになる。 | `/crystal-harness:issue` が、**報告**をあなたの言葉のまま記録する。報告は次のビルドに一緒に渡され、そのラウンドの verdict は、直っている、まだ残っている(blocking issue になり、ラウンドは fail)、あなたに差し戻す、のいずれかを答えなければならない。答えていない verdict はスクリプトが却下する。報告を解決済みにするのは evaluator が観測した結果だけで、run が完了したあとの報告は、pass した final assessment を再開する。 |

## インストール

```bash
git clone <this repo>
claude
```

続いて Claude Code の中で次を実行します。

```
/plugin marketplace add YukiTominaga/claude-harness
/plugin install crystal-harness@crystal-harness
```

未コミットのチェックアウトでローカル開発する場合は、代わりにローカルパスからマーケットプレイスを
追加します。

```
/plugin marketplace add /absolute/path/to/claude-harness
/plugin install crystal-harness@crystal-harness
```

追加したら Claude Code を再起動してください。インストールせずに使い捨てで試すなら、次のように起動します。

```bash
claude --plugin-dir /absolute/path/to/claude-harness/crystal-harness
```

インストールできたか確認します。インベントリに agent 4つ、MCP サーバー 1つ、hook 3つ、skill 14個
が表示されれば正常です(9つのコマンドが、5つのリファレンス skill と合わせて skill として数えられます)。
このほかに `evaluate` と `diagnose` の2つの workflow があります。

```bash
claude plugin details crystal-harness
```

`python3`(権限を強制する hook と補助スクリプト用)と `node`/`npx`(Playwright MCP 用。
初回利用時に取得され、ブラウザ検証をオンにしたときだけ必要)が必要です。

任意: [`openai/codex-plugin-cc`](https://github.com/openai/codex-plugin-cc) を入れると、
各ラウンドの diff に Claude 以外のモデルによる独立レビューも付きます。

```
/plugin marketplace add openai/codex-plugin-cc
/plugin install codex@openai-codex
/codex:setup
```

ハーネスは codex プラグインの `codex-companion.mjs` を探し、準備ができているかを問い合わせて
検出します。インストール済みでも未認証ならレビューできないので「なし」とみなします。codex がなくても
何も壊れません。後述の「独立レビュー」を参照してください。

### アップデート

```bash
claude plugin marketplace update crystal-harness
claude plugin update crystal-harness@crystal-harness
claude plugin list --json | grep -A1 crystal-harness   # "enabled": true を確認
```

`plugin update` が新しいバージョンをインストールしたものの **disabled** のまま残した事例が、
一度だけ確認されています(Claude Code 2.1.226)。症状は、次のセッションで `/crystal-harness:*`
コマンドがすべて `Unknown command` になることです。`enabled` が false なら
`claude plugin enable crystal-harness` を実行してから再起動してください。

**0.16.0 で、generator の報告ファイルの名前を `report.md` から `build-notes.md` に変えました。**
builder の報告も `reports/<name>.md` から `reports/builder-<name>.md` に変わっています。古い
バージョンで始めた run も、アップデート後にそのまま続けられます。ラウンドの報告を読む側は
`build-notes.md` を読み、それが無いときだけ旧名の `report.md` を読みます。両方あるときは旧名を
無視します。詳しくは「[`build-notes.md`(旧 `report.md`)](#build-notesmd旧-reportmd)」を参照してください。

**0.19.0 で、スプリントなしのモード、スプリント数の上限、予算上限を廃止しました。** すべての run は、
スプリントのループのあとに final assessment を行う形になり、`/crystal-harness:build` は引数を
取りません。既存の `config.json` にある `useSprints`、`maxSprints`、`maxRunTokens`、
`maxRunCostUsd`、`costPerMTokUsd` は無視されます。古いバージョンでスプリントなし
(`useSprints: false`)で作った run が、アップデート後にスプリントのループにかけられることは
ありません。その run は final assessment から続行し、1回きりのビルドが途中で中断されていた run は、
止まってあなたに判断を仰ぎます。詳しくは [`commands/build.md`](commands/build.md) の
「A run started before 0.19.0」を参照してください。

**0.20.0 で backlog を追加しました。既存の run で移行が必要なものはありません。**
plan の `backlog.jsonl` は、最初の項目が記録されるときに作られます。アップデート後に見え方が変わる
点が2つあります。1つは、backlog によって仕様が増えた run が2回目の final assessment を受けることです。
その issue は issue の記録の中で、1回目の `final/…` とは別に `final-2/…` と呼ばれます。もう1つは、
`/crystal-harness:plan` が、ビルドを始めた run を計画し直さなくなったことです。止まって
`/crystal-harness:backlog` を案内します。詳しくは「[backlog](#backlog)」を参照してください。

**0.21.0 で `/crystal-harness:issue` を追加しました。既存の run で移行が必要なものはありません。**
plan の `reported-issues.jsonl` は、あなたが最初に欠陥を報告したときに作られます。アップデート後に
見え方が変わる点が1つあります。`done` になった run に対する `/crystal-harness:build` が、backlog だけを
見るのではなくなったことです。`done` のあとであなたが欠陥を報告していれば、pass した final assessment を
再開します。修正1回と再チェック1回で、新しいスプリントはありません。詳しくは
「[あなたが報告する不具合](#あなたが報告する不具合)」を参照してください。

**0.22.0 で、仕様を増やすときのコストを下げました。既存の run で移行が必要なものはありません。**
アップデート後に動きが変わる点が3つあります。

- **final assessment が pass したら run は終わります。** 承認済みの backlog の項目を、そのまま新しい
  スプリントと新しい final assessment に持ち込むことはなくなりました。項目は、あなたがもう一度
  `/crystal-harness:build` を実行するまで待ちます。
- **提案の承認が1通りではなくなりました。** `/crystal-harness:backlog` は、作るか、保留するか、
  書くだけにするかを尋ねます。「書くだけ」は、今のビルドがすでにしていることを仕様に書き込むだけで、
  スプリントも評価も行いません。アップデート前に記録された承認は、これまでどおり「作る」を意味します。
- **ゼロから採点するのは、run の最初の final assessment だけです。** backlog のスプリントのあとの
  final assessment は、pass した final のラウンドに対する再チェックとして始まります。

詳しくは「[backlog](#backlog)」を参照してください。

**0.23.0 で、開発の単位を plan に分けました。** plan が `done` になったあと、同じリポジトリで
`/crystal-harness:plan <アイデア>` をもう一度実行すると、次の機能が新しい plan として始まります。
plan ごとに `.harness/plans/NN-<slug>/` があり、仕様、スプリント、final assessment、backlog、
issue の記録、コスト台帳をそれぞれ持ちます。アップデート後に変わる点は次のとおりです。

- **新しく init したプロジェクトでは、`.harness/` 直下に `state.json` や `spec.md` はありません。**
  init が書くのは `config.json` と空の `plans.json` だけで、plan のディレクトリは
  `/crystal-harness:plan` が作ります。
- **0.23.0 より前に始めた run は、そのまま動きます。** その run の唯一の plan は `.harness/` 直下に
  あるものとして扱われ、途中で移動されることはありません。`done` になったあとで
  `/crystal-harness:plan` を実行すると、まず `.harness/plans/01-<slug>/` へ中身を変えずに移し
  (その移動だけを1コミットにします)、続けて plan 02 を始めます。
- **`/crystal-harness:backlog` と `/crystal-harness:issue` は現在の plan に記録します。** 完了した plan の
  backlog に項目を足すことはできません。`BL-n` と `H-n` の番号は plan ごとに 1 から始まります。
- **`/crystal-harness:status` は最初に plan の一覧を出します。** `/crystal-harness:status <plan-id>` で
  完了した plan を見られます。

詳しくは「[plan: 開発の単位](#plan-開発の単位)」を参照してください。

**0.24.0 で `/crystal-harness:loop` を追加しました。移行が必要なものはありません。**
あなたが `harness:approved` のラベルを付けた GitHub issue を1件ずつ、専用ブランチ上の plan として
ビルドし、最後に draft の pull request を開きます。実行しないプロジェクトでは何も変わりません。
GitHub CLI が必要です。`config.json` の `harness.issueLoop` は任意です。詳しくは
「[issue ループ](#issue-ループ)」を参照してください。

**0.25.0 で issue ループを並列にしました。** `/crystal-harness:loop` は、複数の issue を同時に、
それぞれ専用の git worktree とヘッドレスの Claude Code セッションで、GitHub の issue 依存関係が示す
順序でビルドします。0.24.0 のループを使っていたプロジェクトで変わる点は次のとおりです。

- **`harness.issueLoop.workerPermissionMode` の設定が必須です。** base ブランチの `config.json` に
  書かれるまで、ループは何も始めません。デフォルトはなく、最初の `/crystal-harness:loop` が尋ねます。
- **次の issue を取り上げる前にマージを待たなくなりました。** 順番にビルドすべき issue は、GitHub の
  「blocked by」でそう宣言する必要があります。`maxParallel: 1` にすると1件ずつになりますが、
  それでもあなたのマージは待ちません。
- **blocked の issue がループを終わらせなくなりました。** 止まるのは、その issue とそれに依存する
  issue だけです。
- **0.24.0 で進行中だった issue** は、そのまま引き継がれます。次の回がそのブランチから worktree を作り、
  ワーカーを付けます。

**0.26.0 で、1スプリントにかかる時間を短くしました。移行が必要なものはありません。** 進行中の run も
そのまま続けられます。アップデート後に変わる点は次のとおりです。

- **contract の作業は、デフォルトで低い effort で動きます。** スプリントの contract を起草・修正する
  generator は、定義の `xhigh` ではなく `high` で起動し、contract をレビューする evaluator は `high`
  ではなく `medium` で起動します。実装、修正、QA はこれまでどおりです。`harness.agentOptions` で、
  ステップごとに変えられます。
- **QA ラウンド前後の機械的な手順を、オーケストレーターが2つのコマンドで済ませます。**
  `round.py before-qa` は codex レビュー、テスト変更レポート、ルールの照合を同時に実行します。
  `round.py after-qa` は verdict を検証して記録し、`state.json` を更新し、当てはまる停止ルールを
  添えてラウンドの報告を出します。束ねられる側のスクリプトは変わっていません。
- **新しい設定が3つあります。どれも、設定するまで何も変わりません。** `browserVerification: "final"`
  (ブラウザは final assessment だけ)、`contractReview: false`(contract を evaluator がレビュー
  しない)、`agentOptions`(ステップごとの effort とモデル)です。どれも何かを手放します。
  「[スプリントを短くする](#スプリントを短くする)」を参照してください。
- **`ledger.py report` が、時間がどこに使われたかを示します。** ステップ別の表(遅い順)と、
  経過時間のうちエージェントの合間に使われた分です。

## クイックスタート

```
/crystal-harness:init
/crystal-harness:plan a pomodoro timer with session history
/crystal-harness:build
```

`/crystal-harness:init` はプロジェクトごとに1回だけで、検出した config を表示して待ちます。`/crystal-harness:plan` は spec を
表示して待ちます。そのあと `/crystal-harness:build` がループ(スプリント、続いて final assessment)
を回し、あなたの判断が必要になったときだけ止まります。

いつでも使えるコマンド:

```
/crystal-harness:status [plan-id]      # plan の一覧、run の現在地、ここまでのコスト、各 issue のその後、あなたが報告したもの、backlog
/crystal-harness:qa [n|final]          # 現在の作業ツリーを単独で採点
/crystal-harness:resume                # クラッシュ、/clear、新しいセッションの後に再開
/crystal-harness:rules                 # 戻ってきた欠陥を、承認済みのプロジェクトルールにする
/crystal-harness:backlog [text]        # 仕様が扱っていないことを追加する、またはエージェントの提案を判断する
/crystal-harness:issue [text]          # 壊れているものを報告する、または自分の報告のその後を見る
/crystal-harness:loop [interval|once|status|stop]  # 承認ラベルを付けた GitHub issue を、それぞれ専用の worktree とセッションで plan としてビルドし、draft の pull request にする
```

plan が `done` になったあとの次の機能は、もう一度 `/crystal-harness:plan <アイデア>` で始めます。
それは独立した plan になり、専用のディレクトリと、あなたが先に確認する仕様を持ちます
(「[plan: 開発の単位](#plan-開発の単位)」)。

現在の plan の仕様に、計画のあとで何かを入れる手段は、run が完了したあとも含めて `/crystal-harness:backlog` です。
追加すると、次の `/crystal-harness:build` がそれを実装し、プロダクトをもう一度評価します。
`/crystal-harness:issue` はその逆の場合、つまり仕様がすでに述べていることをプロダクトがしていない
場合に使います。仕様はそのままで、次のビルドに報告が渡され、そのあとの verdict が、直ったかどうかを
答えなければなりません。

> プラグインのコマンドには名前空間が付きます。実際に打つのは `/init` ではなく
> `/crystal-harness:init` です。

## `.harness/` の成果物の約束事

エージェント間の受け渡しはすべてファイルで行います。どのエージェントも、他のエージェントの会話を
見たことを前提にしてはいけません。

```
.harness/
├── config.json          # ハーネスの設定(プロジェクト共通)
├── plans.json           # どの plan があり、どれが現在の plan か(scripts/plans.py だけが書く)
├── rules.json           # 人間が承認したプロジェクトルール(プロジェクト共通)
├── artifacts/           # Playwright の作業出力。browser モードのみ(gitignore 対象)
├── captures/            # 書けなかったファイルを差し戻したエージェントの最終応答
└── plans/
    ├── 01-pomodoro-timer/   # 完了した plan。読み取り専用の記録
    └── 02-csv-export/       # 現在の plan
        ├── spec.md              # planner の出力: この plan が追加・変更すること
        ├── state.json           # この plan の run の状態
        ├── ledger.jsonl         # コスト台帳。hook がエージェントの transcript から追記する
        ├── issues.jsonl         # 検証を通ったすべての verdict が挙げた issue と、各ラウンドの記録
        ├── backlog.jsonl        # 仕様を書いたあとで見つかった、この plan が追加でやるべきこと
        ├── reported-issues.jsonl # あなたが報告した欠陥と、各 verdict がそれをどう判定したか
        ├── handoff.md           # コンテキストリセット用の引き継ぎファイル(毎回書き直す)
        ├── journal.md           # 追記のみの、人間向けログ
        ├── sprints/01/          # スプリント番号は plan ごとに 01 から
        │   ├── backlog-items.json # このスプリントの前に planner が spec.md に書き込む、承認済みの backlog の項目
        │   ├── known-issues.json # 以前に見つかり、解決が確認されていない issue。このスプリントの contract に渡される
        │   ├── reported-issues.json # あなたの open の報告。このスプリントのビルドとその evaluator に渡される
        │   ├── contract.md      # generator が提案し、evaluator が受諾する
        │   ├── build-notes.md   # generator の完了報告(完了 / 部分的 / 未着手) + セルフチェック
        │   ├── codex-review.md  # diff の独立レビュー(codex が入っている場合)
        │   ├── test-changes.json # そのラウンドがテストに何をしたか(スクリプトが出力)
        │   ├── rules-to-check.json # このラウンドの diff が当たったプロジェクトルール
        │   ├── proposals/       # エージェントが突き当たった仕様の抜け: generator.json、evaluator.json、evaluator-<lens>.json
        │   ├── diagnosis/       # 診断 workflow のときだけ: 証拠、仮説、診断
        │   ├── lenses/          # 並列評価のときだけ: 観点ごとの verdict
        │   ├── qa.md            # ラウンドの判定(人間向け)
        │   ├── verdict.json     # ラウンドの判定(機械向け)
        │   └── screenshots/
        └── final/01/            # plan の最後の評価。ラウンドごとに1ディレクトリ
            ├── qa.md
            ├── verdict.json
            ├── build-notes.md
            ├── codex-review.md
            ├── test-changes.json
            ├── reported-issues.json
            ├── proposals/
            ├── lenses/
            └── screenshots/
```

### plan: 開発の単位

プロジェクトは **plan** を1つずつ積み重ねて作ります。plan は、1つのアイデアを仕様から final
assessment の pass まで運ぶ開発の単位で、専用のディレクトリ `.harness/plans/NN-<slug>/` に、
自分の `spec.md`、01 から始まるスプリント、final assessment、backlog、issue の記録、コスト台帳、
handoff、journal を持ちます。plan が `done` になったあとの次の機能は、古い plan を伸ばすのではなく
新しい plan として始めます。何を頼み、何を作り、何が見つかったかを、開発の単位ごとに分けて読めます。

```
/crystal-harness:plan a pomodoro timer with session history    # → .harness/plans/01-pomodoro-timer/
/crystal-harness:build                                         # … done
/crystal-harness:plan export the session history to CSV       # → .harness/plans/02-csv-export/
/crystal-harness:build
```

- **現在の plan は1つだけで、書き込まれるのはそこだけです。** `/crystal-harness:build`、`:backlog`、
  `:issue`、`:qa` は現在の plan に対して働きます。完了した plan は記録であり、guard はどの
  エージェントにも、現在の plan 以外のディレクトリへの書き込みを許しません。
- **新しい plan を始められるのは、現在の plan が `done` のときだけです。** ビルド途中の plan が
  あると `/crystal-harness:plan` は止まり、その plan の backlog を案内します。始める前に、
  完了した plan に残っている backlog の項目と open の報告を見せて、どうするかを尋ねます。
  それらは元の plan に残り、新しい plan のビルドが拾うことはないからです。
- **2つ目以降の plan の `spec.md` は、その plan が追加・変更することだけを書きます。** planner は
  以前の plan の仕様を読み、「Builds on」の節でそれらを名指しします。すでにあるものは書き直しません。
- **2つ目以降の plan の final assessment は、その plan の仕様を採点します。** 以前の plan が
  作ったものは、毎ラウンド全体を実行するプロジェクトのテストスイートが守ります。plan の
  `baseCommit` で通っていたテストが落ちれば、どの plan のコードであっても blocking issue です。
  テストがカバーしていない既存機能は再検証されないので、pass の報告はその旨を述べます。
- **`rules.json` と `config.json` はプロジェクトのもの**で、plan をまたいで効きます。
- **完了した plan を読むには** `/crystal-harness:status <plan-id>` を使います。スクリプトでは
  `backlog.py list`、`reported_issues.py list`、`rules.py issues`、`rules.py candidates`、
  `ledger.py report` が `--plan <id>` を取り、`plans.py list` がすべての plan と現在地を一覧します。

backlog と plan の使い分け: 現在の plan の仕事に属する小さな追加は `/crystal-harness:backlog`、
それ自体が1つの機能で、作る前に仕様を見て承認したいものは `/crystal-harness:plan` です。

以下の説明に出てくる `spec.md`、`state.json`、`backlog.jsonl` などのファイルと `sprints/`、`final/` は、
すべて現在の plan のディレクトリの中にあります。

完全な定義、2つの JSON Schema、`handoff.md` のテンプレートは
`crystal-harness:harness-protocol` skill にあります。

### `build-notes.md`(旧 `report.md`)

0.15.1 までは、generator に `report.md` を書かせていました。ところが Claude Code の `Write`
ツールは、サブエージェントが書こうとするファイルの basename が
`/^(REPORT|SUMMARY|FINDINGS|ANALYSIS).*\.md$/i` に合うと、「Subagents should return findings as
text, not write report files」というメッセージで拒否します。このチェックはツール入力の検証の段階で
働き、権限ルールや `PreToolUse` hook より先に効くので、allow ルールでも hook でも権限モードでも
外せません(Claude Code 2.1.332 で確認)。そのため generator は自分の報告を一度も書けませんでした。
プロンプトにあった回り道(同じ内容を Bash の heredoc で書く)は、auto mode の分類器に
「Undermining Oversight」として止められ、ループが止まりました。

- **名前。** `build-notes.md` は、先頭だけでなくどこにも4語のどれも含みません。規則が「先頭が」から
  「含む」に広がっても当たりません。中身(ビルドした側の申告であって判定ではない)を表し、
  `handoff.md`・`journal.md`・`qa.md` とも紛れません。builder の報告は `reports/builder-<name>.md`
  なので、builder の名前が `report-ui` や `summary` でも自分の報告を書けます。
- **古い run。** プラグインのアップデートは run の途中で入りうるので、ラウンドのディレクトリに旧名の
  `report.md` が残っていることがあります。evaluator、`commands/build.md`
  (`scripts/returned_files.py notes-path` 経由)、`team_build.py` は `build-notes.md` を読み、
  それが無いときだけ旧名を読みます。両方あるときは旧名を無視します。builder の旧名
  `reports/<name>.md` も同じ扱いです。guard は新旧どちらの名前も同じように守ります。evaluator は
  読むだけで、書けるのは generator だけです。
- **それでも `Write` が拒否されたとき。** 拒否を回り込めという指示は、どのプロンプトにももうありません
  (Bash でも、別の名前でも)。プラグインの外の規則で `Write` を拒否されたエージェントは、最終応答の
  末尾に `Write rejected:` の行と、`<!-- crystal-harness:begin <name> -->` と
  `<!-- crystal-harness:end <name> -->` で囲んだファイルの本文を置いて止まります。`SubagentStop`
  hook がその最終応答をそのまま `.harness/captures/` に保存し、オーケストレーターは
  `returned_files.py place` を実行します。`place` は、そのエージェントの役割が持つファイルに限って、
  各ブロックを1バイトも変えずに書き、出所を journal に残します。それ以外の場合は何も書かず、run は
  止まって人間に判断を仰ぎます。オーケストレーターが本文を書き写すことはありません。報告は generator
  の証言であり、オーケストレーターが写したものはオーケストレーター自身の言葉になってしまうからです。
  この機械的な経路には人の了承を挟みません。何も判断していないからです。人間には journal と
  ラウンドの報告で知らせます。
- `scripts/test_subagent_filenames.py` が、`agents/`・`skills/`・`commands/`・`workflows/` に出てくる
  `.md` の名前(プレースホルダ入りのものも含む)をすべて集め、Claude Code が拒否する名前があれば
  落ちます。同じ間違いが気づかれないまま出荷されることはもうありません。

`handoff.md` は構造の要になるファイルです。事前のコンテキストをまったく持たない新しいエージェントが、
これだけで作業を続けられなければいけません。書く内容は次のとおりです。

- 現在のゴール
- 完了し、*かつ検証済み*のこと
- 作業が止まった正確な位置
- 壊れていると分かっているもの
- 蒸し返さない決定事項
- **試して却下したアプローチ**
- 重要なファイル
- 次にやることを**1つ**

`handoff.md` のフェーズが `state.json` と食い違っていれば致命的なエラーとして扱い、人間が解消するまで
`/crystal-harness:resume` は続行を拒否します。

### コスト台帳

plan の `ledger.jsonl` は、各エージェントにかかったコストを記録する追記専用のファイルです。
エージェント、フェーズ、スプリント、ラウンド、所要時間のほか、トークン数を input・cache write・
cache read・output の4区分で持ちます。

これを書くのはモデルではありません。エージェント(サブエージェント、workflow のエージェント、
agent team の teammate)が終わるたびに `SubagentStop` hook が `scripts/ledger.py` を実行し、
**そのエージェントの transcript にある全 API リクエスト**の usage を合計します。

以前は Agent ツールが返す `subagent_tokens` を記録していましたが、意図的にやめました。この値は
エージェントの実行全体ではなく、*最後の1リクエスト*の大きさだと分かったからです。Claude Code
2.1.329 での実測では、3リクエストで 64,685 トークンを処理したエージェントが 21,689 と報告しました。
長時間の generator セッションでは差が桁違いになり、以前の台帳はどの run もその分だけ過小に
記録していました。

hook は少しだけ待つ必要もあります。Claude Code がエージェントの最後の応答を transcript に書くのは、
`SubagentStop` の発火から約 100 ミリ秒後です。そのため hook は、1リクエスト足りない transcript を
合計してしまわないよう、最後のメッセージが現れるまで待ってから集計します。

これがあるのは、この設計で繰り返し必要になる最も重要な判断が「*この部品はまだコストに見合っているか*」
であり、それは文章からは答えられないからです。`/crystal-harness:status` は `ledger.py report` の出力
(エージェント別とラウンド別の表、run 全体に占める evaluator の割合)をそのまま表示します。
レポートは、経過時間がどこに使われたかも示します。ステップ別の表(フェーズとエージェントの組を
遅い順に並べたもの)と、「Wall clock」の行です。この行は、run の経過時間を、エージェントの中で
使われた時間(並行して動いたエージェントは1回だけ数えます)と、その合間の時間に分けます。合間の時間は、
オーケストレーターのセッション自身の手番と、それが実行するスクリプトにかかった分です。30分を超える
空きは中断(block、セッションの終了)として数え、どちらにも入れません。

台帳がなければ、後述の「何を外すか」の節はただの意見です。台帳があれば、「evaluator は直近
4スプリントで何も見つけておらず、run のコストの 38% を占めた」は事実になります。

台帳に含まれないものが2つあります。オーケストレーターのセッション自身の使用量と、codex レビューの
トークンです(所要時間は記録しますが、コストはこちらに報告されません)。transcript を読めなかった
場合は `tokens: null` で記録し、レポートが該当する呼び出しの件数を表示します。欠けた値を推定で
埋めることはありません。

### 担当範囲の強制

`hooks/hooks.json` は `PreToolUse` hook を1つ登録します。この hook がブロックするものは、
どれも気づかれないまま設計を壊すものです。

- `harness-generator` が `sprints/NN/` や `final/NN/` の下に `qa.md`、`verdict.json`、
  `screenshots/` を書くこと。generator が verdict を書けるなら、すべての pass が自作自演になる。
- `harness-evaluator` が `.harness/` の外に何かを書くこと。evaluator が採点対象を直せるなら、
  自分が判定するものの作者になってしまう。
- **どちらか一方でも** `codex-review.md` や `test-changes.json` を書くこと。両方が禁止されている
  ファイル。どちらも generator の diff についての証拠で、evaluator が起動する前に用意される。
  generator が書けるなら、セカンドオピニオンや「自分が消したテストの報告」を自作できてしまう。
  evaluator が書けるなら、自分がこれから引用する証拠を編集できてしまう。
- `harness-generator` がラウンドの `lenses/` の下に何かを書くこと。並列評価では、そこにある
  ファイルが verdict そのものだから。
- **どちらか一方でも** `rules.json`、`issues.jsonl`、ラウンドの `rules-to-check.json`、スプリントの
  `known-issues.json` を書くこと。ルールを編集できる generator は、自分を捕まえるはずのルールを
  消せてしまう。既知の issue の一覧を編集できれば、扱いたくない issue を一覧から落とせてしまう。
- **どちらか一方でも** `backlog.jsonl` やスプリントの `backlog-items.json` を書くこと、およびラウンドの
  `proposals/` の下に自分のファイル以外を書くこと。自分のファイルは、generator なら `generator.json`、
  evaluator なら `evaluator.json` か `evaluator-<lens>.json`。backlog を書けるエージェントは、自分の
  提案を自分で承認できてしまう。planner に渡される一覧を編集できれば、誰も承認していない項目を仕様に
  入れられてしまう。他のエージェントの提案ファイルを書ければ、そのエージェントの名前で語れてしまう。
- **どちらか一方でも** `reported-issues.jsonl` やラウンドの `reported-issues.json` を書くこと。
  ラウンドに渡された一覧は両方が読み、どちらも書かない。この記録を書ける generator は、自分の修正を
  検証済みにできてしまう。渡された一覧を編集できれば、答えたくない報告を一覧から落とせてしまう。
- generator 以外が generator の報告(`build-notes.md`、または古い run の旧名 `report.md`。どちらも
  同じ扱い)を書くこと、および builder が自分の `reports/builder-<name>.md` 以外の報告を書くこと。
  報告は generator の証言で、evaluator は読むだけで書き換えない。
- **どのエージェントであれ** `.harness/captures/` を書くこと。オーケストレーターが差し戻された
  ファイルを置くときの元になる最終応答なので、偽造できれば別のエージェントの言葉をでっち上げられる。
- `harness-investigator` がラウンドの `diagnosis/` 以外に書くこと。調査役の仕事は診断であり、
  自分で書き換えたツリーに対する診断は、別のツリーの診断になってしまう。

同じ hook が、オーケストレーターのファイル(`state.json`、`handoff.md`、`journal.md`、
`config.json`、`spec.md`)と `ledger.jsonl` への両者の書き込みも止めます。台帳を編集できる
エージェントは、自分を安く見せられるからです。

それ以外はすべて素通しします。フォーマット用の hook も、汎用のログ用 hook もありません。どちらも
特定の失敗を防がないからです。何も防がない足場こそ、この設計全体が避けようとしているオーバーヘッドです。
残り2つの hook は、それぞれ1つの失敗に対応しています。`SessionStart` は、ここに run がすでにある
ことを知らせます。`SubagentStop` は上のコスト台帳を記録します。モデルが覚えていて書くはずの
エントリは、いずれ書かれなくなるからです。`SubagentStop` はもう1つ、ファイルを差し戻したエージェントの
最終応答を保存します。差し戻されたファイルを、オーケストレーターが写したものからではなく、
エージェントが書いたものから置くためです。

境界での振る舞いとその理由:

- **エージェントは `agent_type` の最後の区切りで見分ける。** Claude Code は、プラグインの
  エージェントを素の名前ではなく `crystal-harness:harness-generator` という形で hook に渡す。
  0.10.0 より前の guard は、届いた値をそのまま素の名前と比較していたため何にも一致せず、すべての
  書き込みを許可していた。インストールされたすべてのコピーで起きていたが、症状は何も出ず、素の名前を
  使っていた guard 自身のテストも通っていた。現在のテストは、名前空間付きの形を最初に確認する。
- **fail closed(失敗時は拒否)にしている。** イベントを解析できない場合や `python3` がない場合、
  guard は exit 2 で終了し、説明付きで呼び出しをブロックする。検査できなかったものを通してしまう
  guard は、guard がないより悪い。
- **パスは `realpath` で解決し、大文字小文字を区別せずに比較する。** そのため
  `.harness/../src/App.tsx` も、`.harness/` 内に仕込んだシンボリックリンクも、大文字小文字を区別しない
  ファイルシステム上の `.HARNESS/sprints/01/VERDICT.JSON` もすり抜けられない。
- **Bash のカバー範囲は意図的に非対称。** generator は、シェルコマンドの中で verdict 系の成果物の名前を
  出すこと自体を禁止されている。一方、evaluator の Bash は監視*しない*。evaluator はプロジェクトの
  install、build、test、dev、`curl`、`sqlite3` を実行するので、リダイレクトを嗅ぎ回る仕組みを置くと、
  捕まえる違反より壊す run のほうが多くなる。この残った穴があるため、エージェントのプロンプトでも
  同じルールを明記している。

ポリシーは `scripts/guard_harness_artifacts.py` にあり、`hooks/hooks.json` から `python3` で直接
呼ばれます(python3 がある前提です)。

## 設定リファレンス

`.harness/config.json` は、あなたの確認を経て `/crystal-harness:init` が書き出します。

```jsonc
{
  "commands": {
    "install": "npm install",
    "dev": "npm run dev",
    "build": "npm run build",
    "test": "npm test",
    "backendDev": "uvicorn app.main:app --reload"   // バックエンドがなければ null
  },
  "urls": {
    "app": "http://localhost:5173",
    "api": "http://localhost:8000"                  // バックエンドがなければ null
  },
  "database": {                       // バックエンドがなければ null
    "kind": "sqlite",
    "file": "./app.db",               // evaluator がこれを直接読む
    "url": null
  },
  "harness": {
    "useEvaluator": true,
    "contextReset": true,             // false → フェーズをまたいで同じエージェントを使い続ける
    "browserVerification": false,     // true → Playwright で UI を操作する。"final" → final assessment のときだけ
    "contractReview": true,           // false → contract は validate_contract.py が確認するだけで、誰もレビューしない
    "codexReview": "auto",            // "auto" | true | false
    "teamBuild": false,               // true → 最初のビルドを builder の teammate に分担させる
    "maxBuilders": 3,                 // チームビルドのときだけ: builder の数の上限
    "diagnoseRecurringIssues": false, // true → 戻ってきた blocking issue を診断する
    "parallelEvaluation": false,      // true → 観点ごとに evaluator を立て、スクリプトで統合する
    "reproduceBlockingIssues": true,  // 並列評価のときだけ: blocking issue を1件ずつ再現させる
    "maxRevisionsPerSprint": 5,
    "maxAcceptanceCriteria": 20,      // スプリント contract あたりの上限。validate_contract.py が強制
    "maxFinalQaRounds": 5,
    "agentOptions": {                 // 任意: 各ステップのエージェントを起動するときの effort とモデル
      "contract":       { "effort": "high" },    // この2つがデフォルト。
      "contractReview": { "effort": "medium" },  // 書かなかったステップは、エージェントの定義どおりに動く
      "build":          { "effort": "high" },    // 例。定義では xhigh
      "sprintQa":       { "model": "sonnet" }    // 例。ステップは contract、contractReview、build、revision、sprintQa、finalQa
    },
    "issueLoop": {                    // 任意。読むのは /crystal-harness:loop だけ
      "workerPermissionMode": "auto", // ワーカーの起動に必須。デフォルトなし: "auto" | "acceptEdits" | "dontAsk" | "bypassPermissions"
      "maxParallel": 5,               // 同時に動かすワーカーのセッション数。1〜10
      "labelPrefix": "harness",       // ラベルは <prefix>:approved、:in-progress、:review、:blocked
      "repo": null,                   // "owner/name"。null → origin リモートから読む
      "baseBranch": null,             // null → リポジトリのデフォルトブランチ
      "worktreeDir": null             // null → リポジトリの隣の <リポジトリ名>-worktrees/
    }
  }
}
```

既存のリポジトリでは、`/crystal-harness:init` が `package.json` の scripts、lockfile、
フレームワークの設定、`pyproject.toml`、ORM の設定から `commands`・`urls`・`database` を検出し、
それぞれの値をどこから取ったかを添えて表示します。デフォルト値が使われるのは、何もない新規ディレクトリ
のときだけです。**dev コマンドを勝手に作ることは絶対にありません。** 検出結果が曖昧なら、推測せずに
質問します。

スプリントの数にも、run が使ってよい量にも上限はありません。スプリントがいくつになるかは仕様の
feature ordering で決まり、ループが止まるのは停止ルールに当てはまったときだけです。つまり、
修正回数を使い切った(`maxRevisionsPerSprint`)、同じ issue が何度も戻ってくる、final assessment が
収束しない(`maxFinalQaRounds`、デフォルト 5)といった場合です。

`browserVerification` のデフォルトは `false` で、これが QA ラウンドを安くする変更です。Playwright で
アプリを操作するのは evaluator の作業の中で群を抜いて高コストです。しかも、そこで見つかるものの大半は
*見た目*の問題です。ビルドを「間違ったもの」にする欠陥は、API・データストア・プロジェクト自身の
テストスイートですでに見つかります。

オフにすると evaluator は `headless` モードで動き、それでも pass を返せます。その pass が何を
カバーし、何をカバーしないかは後述の「検証モード」を参照してください。価値がインターフェースにある
run と、出荷するつもりのものの final assessment では、オンにしてください。

`browserVerification: "final"` はその中間です。スプリントの QA は headless で採点し、final assessment
ではインターフェースを操作します。`contractReview` と `agentOptions` も、1スプリントの長さを決める
設定です。3つとも、それぞれが何を手放すかと合わせて
「[スプリントを短くする](#スプリントを短くする)」で説明しています。

`codexReview` のデフォルトは `"auto"` です。「独立レビュー」を参照してください。

`database` は見た目以上に重要です。evaluator はすべての書き込みをデータストアを直接読んで確認するので、
これがない run では、書き込みを伴う基準すべてが `persistenceVerified: false` になります。さらに
headless モードでは、バックエンドも実行可能なテストスイートもないプロジェクトは一度も pass できません。
何も実行されていないことになるからです。

`harness.*` のフラグはどれも個別にオフにできます。これは意図した設計です。「何を外すか」を参照して
ください。

### 各エージェントが使うモデル

エージェントのフロントマターで設定しています。新しいモデルが出たら、最初に見直すべき箇所です。
`config.json` の `harness.agentOptions` を使うと、定義には触らずに、run の特定のステップだけ
effort やモデルを変えられます。

| エージェント | モデル | Effort | 理由 |
| --- | --- | --- | --- |
| `harness-planner` | `claude-opus-5-5` | `high` | アイデアを仕様へと構造的に展開する |
| `harness-generator` | `claude-opus-5-5` | `xhigh` | 長時間の一貫性と難しい実装 |
| `harness-evaluator` | `claude-opus-5-5` | `high` | 基準との照合だけでなく、デザインと深さを判断する |
| `harness-investigator` | `claude-opus-5-5` | `high` | generator が一度見誤った原因を突き止める |

**コストを動かすレバーはモデルの格ではなく effort です。** 3つのエージェントはすべて Opus 5.5 で動きます。
generator を `xhigh` から `medium` に下げるほうが、どれかのエージェントを Sonnet 5 のような安いモデルに
替えるより、はるかにコストが変わります。安いモデルに手を伸ばす前に、自分の出力を見ながら effort を
振ってみてください。

デフォルトで定義より低い effort で起動するステップが2つあります。スプリントの contract を起草・修正する
generator は `high`、contract をレビューする evaluator は `medium` です。contract の作業は、すでにある
仕様をもとにした短くて型の決まった文書作りです。それを generator 本来の effort で行うと、スプリントごとに
実装1ステップ分に近い時間がかかっていました。

### スプリントを短くする

1スプリントは、contract、contract レビュー、実装、(codex レビュー、)QA という、順番に動く5つの
エージェントでできています。ラウンドが fail するたびに、実装と QA がもう1回ずつ加わります。
あなたのスプリントがそのどこに時間を使っているかは、`ledger.py report` が示します。「By step」の表が
フェーズとエージェントの組を遅い順に並べ、「Wall clock」の行が、経過時間のうちエージェントの中ではなく
合間に使われた分を示します。以下の設定を変える前に、まずこれを見てください。

0.26.0 が設定なしで行い、何も手放さないもの:

- **QA の前に集める証拠を、同時に集めます。** これまでは、codex レビューが終わるのを待ってから、
  テスト変更レポートとルールの照合を始めていました。`round.py before-qa` は3つを一緒に実行します。
- **オーケストレーターがラウンドごとに使う手数が、大きく減ります。** verdict の検証、issue の記録、
  あなたの報告への答えの記録、提案の回収、`state.json` への点数の転記、blocking issue が何回
  戻ってきたかの集計、台帳からのラウンドの数字の取得は、それぞれ1手でした。しかも1手ごとに会話全体を
  読み直します。`round.py after-qa` はこれを1手で行い、当てはまる停止ルールも、モデルに計算させず
  自分で出力します。
- **contract の起草とレビューを、低い effort で行います**(上記)。

あなたがオンにできるものと、それぞれの代償:

| 設定 | 何が減るか | 何を手放すか |
| --- | --- | --- |
| `"browserVerification": "final"` | 毎スプリントの QA でのブラウザ操作。ラウンドの中で群を抜いて大きい部分です。スプリントの QA は `headless`、final assessment は `browser` モードで採点します。 | final assessment まで、ブラウザ専用の基準は誰も確認せず、design・originality・craft も採点されません。何にも配線されていないコントロールは、それを作ったスプリントではなく最後に見つかるので、final assessment のラウンドが増えます。 |
| `"agentOptions": {"sprintQa": {"model": "sonnet"}}` | スプリントの QA を、より速く安い evaluator にします。API の欠陥検出の実測では、Sonnet 5.5 は Opus 5.5 と同等(3回実行で 39 件中 38 件、対して1回実行で 13 件中 13 件)で、コストは 1/3〜2/5 でした。 | この実測は、インターフェースの判断や長いビルドについては何も示していません。根拠になるのは `headless` のスプリント QA(`"final"` にしたときの形)に対してであり、`finalQa` に対してではありません。 |
| `"agentOptions": {"build": {"effort": "high"}}` | スプリントで一番長いステップの時間。 | 難しい実装で `xhigh` が稼いでいた分の一部。`/crystal-harness:status` でスプリントごとの `revisions` を見てください。増えているなら、減らした時間が修正ラウンドに回っただけです。 |
| `"contractReview": false` | スプリントあたりエージェント1体。レビューが修正を求めた場合は、さらに最大2体。 | すべての基準がテスト可能で、「あること」ではなく深さをカバーしているか、という確認。上限、スコープの数、既知の issue は、引き続き `validate_contract.py` が強制します。曖昧な基準は QA の段階で `not_verified` や食い違いとして表に出るので、レビューより高くつきます。 |

`"final"` と `sprintQa` の Sonnet 化は、組み合わせて使う想定です。前者によってスプリントの QA が、
後者を実測したのと同じ種類の確認になります。

これらを使っても変わらないこと: generator と evaluator はコンテキストを共有しない別々のエージェントの
ままで、verdict はスクリプトが検証し、run が終わるのは final assessment が pass したときだけです。
ブラウザを少しでも求めていれば、その final assessment は `browser` モードです。

## ループの仕組み

スプリントごとに次を行います。

1. **Backlog。** スプリントの contract を作る前に、あなたが承認済みで、まだ仕様に入っていない backlog の
   項目をスクリプトが渡す。保留した項目は渡さない。たいていは1件もなく、スプリントはそのまま contract に
   進む。項目があれば、新しい planner がそれらを `spec.md` に書き込む。作る項目は feature ordering の
   新しいエントリになり、書くだけの項目はエントリにならない。仕様がすべての項目を名指ししているかを
   スクリプトが確認する。run は、もう一度承認を求めて止まることなく
   先へ進む。スプリントの進行中に承認された項目はこのステップを待ち、そのスプリントの contract は
   変わらない。「backlog」を参照。
2. **Contract。** 新しい generator が、仕様の feature ordering から次のスプリントを切り出して
   `contract.md` を書く。内容は、スコープ、スコープ外、**固定するインターフェース**(evaluator が
   テストするのに必要なルート・テーブル・testid)、項目ごとに1つ以上の受け入れ基準。
   - 1スプリントの目安は 10〜15 基準で、上限は `maxAcceptanceCriteria`(デフォルト 20、
     `validate_contract.py` が強制)。
   - 各基準には、開始状態、操作、観測できる結果(ブラウザ上、API に対して、またはデータストア内)を書く。
   - 上限を超えたスコープは次のスプリントに回す。
3. **レビュー。** 新しい evaluator が5点を確認する。
   - すべての基準がテスト可能か
   - そのスプリントが仕様を前に進めるか
   - 基準が「あること」ではなく*深さ*をカバーしているか
   - generator に任せるべきものまで固定していないか
   - 基準を統合できるか

   言い回しの修正は evaluator が自分で書く amendment(`accepted-with-amendments`)で済ませる。
   contract を差し戻すのは4種類の指摘だけで、修正はその指摘が名指しした箇所だけを直す。最大2ラウンド
   で、それでも合意できなければエスカレーションする。`contractReview: false` のときはこのステップを
   飛ばす。contract は `validate_contract.py` が確認するだけで、誰もレビューしない。
4. **実装。** 新しい generator が実装する。チェックポイントごとに commit し、プロジェクト自身の
   build / typecheck / test を実行して自分の失敗を直し、`build-notes.md` に「完了したこと」「部分的なこと」
   「手を付けなかったこと」を書く。あなたが報告した欠陥のうちまだ open のものは、そのスプリントが
   やるべき作業として contract と一緒に generator に渡され、スプリントの evaluator は1件ずつ
   答えなければならない。「あなたが報告する不具合」を参照。
5. **独立レビュー。** `codex` プラグインが使えれば、evaluator を起動する前に、Claude 以外のモデルが
   スプリントの diff をレビューし、結果を `codex-review.md` に書く。codex がない、または未認証なら、
   1行知らせてラウンドを続ける。
6. **コンテキストリセット。** `state.json` と `handoff.md` を書いてから、evaluator を
   コンテキストを共有しない新しいエージェントとして起動する。evaluator に渡すのはファイルパスだけで、
   generator が「動く」と主張している内容は伝えない。
7. **評価。** evaluator は `browserVerification` を見て検証モードを選ぶ。
   - `browser` モードでは、Playwright でアプリを操作する。クリック、入力、ドラッグ、リサイズ、
     タブ移動、空状態やエラー状態の誘発、コンソールとネットワークの確認まで行う。
   - どのモードでも、**UI の外ですべての書き込みを確認する**(`curl` とデータストアの直接読み取り)。
     プロジェクトのテストスイートを実行し、API の失敗パスを叩き、`codex-review.md` も含めてコードを
     読んで各失敗の原因を特定する。
   - `qa.md`、`verdict.json`、スクリーンショットを書く。
8. **分岐。** pass なら commit して次のスプリントへ。fail なら、新しい generator が
   **blocking issue だけ**を対象に修正する。
9. **無限ループせずに止まる。** 次のどれかに当てはまったら、run を止めてあなたに判断を仰ぐ。
   - 修正回数を使い切った
   - 同じ blocking issue が3回再発した
   - evaluator が2回 degraded で動いた
10. **Final assessment。** feature ordering を消化し、backlog にもそこへ加える承認済みの項目がなければ、
    新しい evaluator が、自分で導出した `SPEC-n` 基準を使って `spec.md` に対してプロダクト全体を
    採点する。final のどのラウンドにも、あなたの open の報告が渡される。fail なら blocking issue に
    対するビルドラウンドを回して再評価する。これは最大 `maxFinalQaRounds` ラウンド(デフォルト 5)までで、それでも pass しなければ run を止めてあなたに
    判断を仰ぐ。pass なら **run は完了する。** backlog は見ず、自分からスプリントに戻ることもない。
    final のラウンドが残した提案も、その間にあなたが承認した項目も、あなたを待つ。取り上げてほしく
    なったら、もう一度 `/crystal-harness:build` を実行する。作る項目には新しいスプリントが回り、
    そのあとプロダクトを、pass したラウンドに対する再チェックとしてもう一度評価する。書くだけの項目は
    仕様に書き込まれるだけで、ほかには何も起きない。`done` になった run にあなたの
    open の報告がある場合、run はスプリントには戻らない。次の `/crystal-harness:build` が、pass した
    final assessment を再開し、修正1回と再チェック1回を行う。

### ルーブリック

6つの観点を、それぞれ行動レベルのアンカー付きで 0〜5 点で採点します。

| 観点 | 閾値 | | Headless |
| --- | --- | --- | --- |
| **Product depth** | ≥ 4 | 機能が本物か、見かけ倒しか | 採点する |
| **Functionality** | ≥ 4 | 境界ケースやエラーパスも含めて端から端まで動くか | 採点する |
| **Code quality** | ≥ 3 | 責務の境界、重複、エラー処理、意味のあるテスト | 採点する |
| **Design quality** | ≥ 4 | 全体としてまとまり、独自の雰囲気と個性があるか | 免除 |
| **Originality** | ≥ 4 | ライブラリのデフォルトではなく、意図した判断があるか | 免除 |
| **Craft** | ≥ 3 | タイポグラフィ、余白、状態表示、コントラスト、レスポンシブ | 免除 |

**適用される閾値のうち1つでも下回ればスプリントや run は fail になり、閾値そのものが重み付けに
なっています。** depth・design・originality は 4、craft と code quality は 3 です。別途計算して保存する
重み付きスコアはありません。

headless モードで免除される3つは、描画されたインターフェースについての判断です。ブラウザがなければ
`null` と採点され、`null` は適用される閾値を決して満たしません。

実際に試していない基準は `not_verified` で、`pass` には絶対になりません。`not_verified` は pass の
根拠としても数えません。blocking issue にはすべて、再現手順、観測結果、期待結果、スクリーンショット、
**そして原因**を付けます。原因は失敗を観測した*後で*コードから特定し、観測する前に推測してはいけません。
あなたが報告した欠陥が、evaluator の確認でまだ残っていれば、それも blocking issue で、同じ基準で
記録します。

較正例は `skills/qa-rubric/references/calibration-examples.md` にあります。観点ごとに3つ以上、
合計20個です。たとえば次のような例を含みます。

- 磨き上げられているのに低得点になる成果物
- 地味なのに高得点になる成果物
- テストはすべて通るのに depth が 2 のビルド
- 規律正しく見えることそのものが欠陥になっているコードベース

### 検証モード

どの verdict にも、それが作られたモードが記録されます。そして、モードによって `pass` が何を意味して
よいかが決まります。

| モード | いつ | 何を採点するか | pass できるか |
| --- | --- | --- | --- |
| `browser` | このラウンドでブラウザが求められていて、Playwright が応答した | 6観点すべて | できる |
| `headless` | このラウンドでブラウザが求められていない | product depth、functionality、code quality | できる |
| `degraded` | このラウンドでブラウザが求められているのに、Playwright が応答**しなかった** | 届いた範囲だけ | **できない** |

`browserVerification: true` はすべてのラウンドでブラウザを求め、`false` はどのラウンドでも求めません。
`"final"` は final assessment で求め、スプリントの QA では求めません。したがって、この設定のもとで
`headless` で採点されたスプリントは、設定どおりに動いた結果であり、カバー範囲を失ったラウンドでは
ありません。degraded が2回続いたら止まる、というルールの数にも入りません。

下の2つの区別が、この機能の設計のすべてです。**headless は「誰も頼んでいない検証」、degraded は
「頼まれたのに実行できなかった検証」です。** run が、設定されたカバー範囲を黙って失うことはありません。
degraded が2ラウンド続くとループは止まります。headless のラウンドは何も壊れていないので、この数には
入りません。

`headless` モードの evaluator は Playwright に触れません。やることは次のとおりです。

- install、build、アプリの起動
- プロジェクトのテストスイートの実行
- そのラウンドが触れたすべてのエンドポイントを、失敗パスも含めて叩く
- 各書き込みを、データストア上とバックエンド再起動後の両方で確認する
- コードを読んで code quality を採点する

design・originality・craft は `null` と採点します。0 点ではなく、スタイルシートから推測した点数でも
ありません。これらの閾値は免除されます。本当にブラウザが必要な基準は `browserOnly: true` 付きの
`not_verified` になり、`/crystal-harness:status` がその件数を報告します。ブラウザをオンにして再実行
すべきかは、この件数で判断します。

ルーブリックの半分を免除して安全なのは、残り半分をきちんと稼いだときだけです。そのため headless の
pass には追加の条件があります。

- 実際に何かが実行されたこと(`apiVerified` または `testsVerified`)
- 少なくとも1つの基準が pass していること
- `not_verified` の基準が**すべて**ブラウザ専用のものであること。それ以外の抜けがあれば、browser
  モードと同じく pass をブロックする

`scripts/validate_verdict.py` が、6つの閾値そのものと合わせてこれをすべて強制します。オーケストレーター
は、却下された verdict を好意的に解釈しないよう指示されています。

headless で捕まえられないものをはっきり書いておきます。**何にも配線されていないコントロール**です。
処理は存在し、エンドポイントは動き、行も変わるのに、それを呼ぶはずのボタンが呼んでいない、という
ケースです。これがトレードオフであり、出荷するつもりのものの final assessment を
`browserVerification: true` で回すべき理由です。

このフラグで節約*できない*ものが1つあります。プラグインは `.mcp.json` で Playwright MCP を登録し続ける
ので、サーバーはセッションと一緒に起動します。プラグインの MCP ブロックには条件分岐がないためです。
節約になるのはラウンド側です。時間を食っているのはサーバーの起動ではなく、evaluator のブラウザとの
往復だからです。

### そのラウンドがテストに何をしたか

evaluator はプロジェクトのテストスイートを2つの場面で頼りにします。スイートが落ちれば、それは
決定的な証拠です。そして再チェックのラウンドでは、スイートが通っていることを根拠に、前回 pass した
基準を検証し直さずに*持ち越し*ます。ところが、そのスイートを書くのは generator です。つまり
generator には、正しくないまま通す手段があります。落ちるテストを消す、skip する、テストコマンドを
必ず成功する別のものに差し替える、のいずれかです。どれもスイートを赤くしません。

そこで evaluator が動く前に、`scripts/test_changes.py` がラウンドの diff を読み、ラウンドの
ディレクトリに `test-changes.json` を書きます。内容は、追加・変更・削除されたテストファイル、
削除されたテストケース、追加された skip や `.only` の印、`package.json` の `scripts.test` の変更、
そして `weakened` というフラグです。evaluator はスイートを頼る前にこれを読み、理由の示されていない
削除を blocking issue として扱います。

誰の判断にも依存しない部分もあります。レポートが `weakened` のとき、
`validate_verdict.py --test-changes` は、以前のラウンドから pass を持ち越した verdict を却下します。
そのラウンドは全体を検証し直すことになります。この判定は意図的に厳しめです。正当なリファクタリングでも
反応することがありますが、誤検知のコストは「1ラウンド分の全件検証」で済むのに対し、見逃しのコストは
「誰も稼いでいない pass」だからです。

codex レビューと同じく、このファイルはどちらのエージェントも書けません。guard が両方を止めます。

### issue の記録

ラウンドの `verdict.json` は、同じスプリントの次のラウンドで上書きされます。issue の履歴は verdict
には残りません。そこで、検証を通った verdict が出るたびに(issue のない pass も含めて)、
`scripts/rules.py record` が plan の `issues.jsonl` に追記します。追記するのは、issue ごとの1行
(blocking かどうかを問わず、再現手順・期待される動作・原因つき)と、ラウンドそのものの1行です。
ラウンドの行があるので、issue を1つも挙げなかったラウンドも「前のラウンドの issue を解消した
ラウンド」として数えられます。

`rules.py issues` がこの記録を読み、各 issue がその後どうなったかを出します。
`/crystal-harness:status` がこれを表示し、run は終了時に最初の1行を表示します。

```
4 issue(s) recorded: 1 open blocking, 1 open non-blocking, 1 unconfirmed, 1 resolved

Open — in the latest recorded round of its sprint, or of its final assessment
  sprint-02/B-1  blocking  rounds 1, 2; last at 461a708
     Cards cannot be dragged between columns
     cause: web/board.js:88 — drop handler reads the column id from the dragged card
  ...
Resolved — blocking, and gone when a later round re-checked it by its repro
  sprint-01/B-1  blocking  round 1; gone in round 2 at d035079
```

状態はどこにも保存せず、毎回記録から導きます。だから古くなりません。そして、記録が裏づける
ことだけを言います。

- **open(未解決)** — その issue が、自分のスプリント(または自分の final assessment)の最新の
  ラウンドにある。
- **resolved(解決済み)** — blocking だった issue が、後のラウンドにない。再チェックのラウンドは、
  以前の blocking issue をすべて再現手順で検証し直すので、そこにないことは確認の結果である。
  どのラウンド、どのコミットで消えたかも出す。
- **unconfirmed(未確認)** — non-blocking だった issue が、後のラウンドにない。non-blocking issue を
  再確認する役は誰にもないので、ないことは修正の証拠にならない。

**issue の id は、1つのスプリント、または1回の final assessment の中でだけ意味を持ちます。** evaluator が
id を使い回すのは、直前のラウンドから残った欠陥に対してだけで、ほかのスプリントの verdict は
読みません。スプリント 1 の `B-1` とスプリント 2 の `B-1` は、ラベルが同じだけの別の issue です。
記録を読む側は、issue をどこで挙がったかと合わせて呼び(`sprint-02/B-1`、`final/B-api-1`)、
一方を他方の再発として数えることはありません。
backlog の項目を実装したあとの2回目の final assessment は、それだけで独立した範囲になります
(`final-2/B-1`)。final のラウンドがどの final assessment に属するかは、`rules.py record` が記録の
並び順から割り出します。

スプリントの issue は、スプリントが終わった時点のまま残ります。最後の verdict にあった
non-blocking issue は、何かが見直すまで open のままです。これが「run が知っていたのに直さなかった
こと」の一覧になります。

**次の contract がそれを見直します。** 修正ラウンドは blocking issue だけを
扱うので、この仕組みがなければ non-blocking issue は二度と見られません。各スプリントの contract を
書く前に、`rules.py carry` が resolved でない issue をすべて `sprints/NN/known-issues.json` に
書き出します。contract は `## Known issues` の節で、その1件ずつについて、このスプリントで
引き受けるか見送るかを書かなければなりません。

```markdown
## Known issues
- sprint-01/N-2 — taken: AC-7
- sprint-01/N-3 — left: not in code this sprint opens
```

- **どれを引き受けるかは generator が決める。** 受け入れ基準の上限はほかと共通です。目安は、
  このスプリントでどのみち開くコードにある issue と、スコープ内の機能が依存している issue。
  引き受けることは必須ではなく、言及することが必須です。issue を書き漏らした contract、
  渡されていない issue を挙げた contract、存在しない基準で引き受けた contract は、
  `validate_contract.py --known-issues` が却下する。
- **引き受けた issue を閉じるのは generator ではなく evaluator。** contract が、その issue を
  カバーする基準を名指しする。スプリントの verdict でそれらがすべて pass になると、
  `rules.py record` が「このスプリントが閉じた」と記録に残し、`rules.py issues` はスプリントと
  基準つきで resolved と表示する。同じスプリントの後のラウンドでその基準が fail すれば、
  issue は open に戻る。
- **見送った issue は、次のスプリントに渡される。**

最後のスプリントが終わった時点でまだ見送られたままの issue には、渡す先の次の contract が
ありません。その issue は `rules.py issues` が出す一覧に残ります。

### プロジェクトルール

コンテキストリセットとは、evaluator が毎ラウンド、以前のラウンドを何も知らない状態で始まるという
ことです。それが狙いですが、同時に、一度見逃した種類の欠陥はまた見逃しうるということでもあります。
プロジェクトルールは、リセットを越えて残る記憶です。データとして持ち、コードで適用します。

- `/crystal-harness:rules` が issue の記録を読み、**戻ってきたもの**(2ラウンド以上に現れた issue、2つ以上の
  別々の issue の原因とされたソースファイル)を拾う。価値のある候補にはルールの下書きを作り、
  あなたが承認したものだけを保存する。1回だけ起きたことは逸話にすぎず、逸話から作ったルールは
  チェックリストを雑音で埋める。
- ルールは、具体的な確認内容(`check`)と、**diff から読めるトリガー**(パスの glob と、追加行に
  含まれるキーワード)の組。トリガーのないルールは拒否される。評価の前に `rules.py match` が、
  このラウンドの diff が当たったルール(たいていはゼロ件)を `rules-to-check.json` に書く。
  ラウンドが尋ねられるのは、自分の diff が触れた範囲のことだけになる。
- evaluator は、挙げられた確認をプロダクト上で1つずつ行い、ルールの ID を verdict に列挙する。
  1つでも漏らした verdict は `validate_verdict.py --rules` が却下する。成り立たなかったルールは
  blocking issue になる。

ルールはプロジェクトごとで、`.harness/` の中に置きます。あるコードベースの失敗から学んだルールは、
別のコードベースでは雑音だからです。ルール、記録、ラウンドに渡された一覧のどれも、エージェントは
編集できません。

### backlog

`spec.md` は、コードが1行もないうちに書かれます。そのあとで、仕様が扱っていないものが2種類
出てきます。1つは、run の途中や完了後にあなたが思いつく要件です。もう1つは、エージェントが実装中や
採点中に突き当たる抜けです。作業の中で決めなければならなかったことについて仕様が何も言っていない、
あるいは仕様が自己矛盾している、という場合です。どちらも欠陥ではないので、issue の記録には
入りません。issue とは、プロダクトが仕様の言うことに届いていないことです。ここで届いていないのは
仕様のほうです。しかも、どちらにもほかに行き場がありませんでした。contract は受諾されたら変えられず、
スプリントは `spec.md` だけから切り出され、final assessment は `spec.md` だけを採点するからです。
plan の `backlog.jsonl` がこの両方を持ち、`scripts/backlog.py` が管理します。

項目が入る経路は2つあります。

- **あなた**が、いつでも `/crystal-harness:backlog <text>` を実行する。スプリントの途中でも、
  スプリントの合間でも、run が完了したあとでもよい。項目はあなたの言葉のまま記録され、膨らませたり
  整えたりはしない。あなたが求めた時点で承認済みになる。
- **エージェント**(generator、evaluator、観点ごとの evaluator)が、ラウンドの `proposals/`
  ディレクトリにある自分のファイルに提案を書く。内容は、仕様に何と書くべきか、抜けを示すものとして
  何を見たか、その間どうしたか。証拠のない提案は拒否される。書いたら、手元の contract の作業を
  続ける。generator は無理のない最小限の判断をして、提案の内容は実装しない。evaluator は、それを
  issue として挙げることも、それを理由に点を下げることもしない。`backlog.py collect` が、contract が
  受諾されたあとと、検証を通った verdict が出るたびに、このファイルを記録する。

**提案は、あなたが承認したものだけが仕様に入ります。そして、承認は1通りではありません。** 引数なしの
`/crystal-harness:backlog` は、提案を1件ずつ、証拠と「今のビルドがすでにそう動いているか」という
提案者の申告とともに表示して待ち、あなたが決めたとおりに記録します。あなたが決めなかった提案は、
待ったままになります。

| 答え | 意味 | 次の `/crystal-harness:build` で起きること |
| --- | --- | --- |
| **作る**(build) | プロダクトを変える必要がある | 仕様に書き込み、スプリントで実装する。完了していた run は、そのあと再チェックされる |
| **保留**(hold) | 作るが、今ではない | 何も起きない。あとで「作る」と答えるまで待つ |
| **書くだけ**(record) | 今の挙動が正しいので、仕様に明記するだけ | planner が1回動いて仕様に書き込む。スプリントも contract も評価もない |
| **却下**(reject) | 採用しない | 何も起きない |

evaluator の提案の大半は3つ目です。仕様があるケースについて黙っていて、ビルドは無理のない判断を
しており、足りないのは仕様の1文だけ、というものです。0.22.0 より前は、こうした提案を承認すると
機能1つ分のコストがかかりました。仕様の改訂、contract と採点付きのスプリント、そして丸ごとの新しい
final assessment です。しかもその final assessment が、次の周回の仕事を提案していました。
「書くだけ」のコストは planner 1回分です。書き込んだ時点では、その内容を誰も検証しません。根拠は
提案者が観測したことで、採点されるのは、ほかの理由で次に final assessment が走るときです。
そのため、「作る」か「書くだけ」かを決めるのはあなたで、提案者ではありません。提案者の `built` は
自分の仕事についての申告にすぎず、誰も「すでに動いている」と言っていない項目を「書くだけ」にすると、
コマンドが警告します。「保留」は、複数の提案を、1件ずつではなく1回のスプリントと1回の
final assessment にまとめるためのものです。自分の仕様に書き足せるエージェントは、自分の目標を自分で決めていることに
なります。generator が verdict を書けないのと同じ理由です。オーケストレーターは何も推薦せず、
何も承認しません。guard は、どちらのエージェントにもこの記録を書かせません。

`backlog.py list` が、各項目が今どの状態にあるかを出します。`/crystal-harness:status` がこれを
表示し、run は終了時に最初の1行を表示します。

```
5 backlog item(s): 1 waiting for approval, 1 approved and held, 1 approved and not yet in the spec, 1 in the spec, 1 rejected
```

issue と同じく、状態はどこにも保存しません。このファイルは、項目、判断、planner が仕様に書き込んだ
ことを追記していくだけの記録で、状態はそこから導きます。

- **`proposed`** — エージェントが挙げ、人間がまだ判断していない。この項目には何も起きない。
- **`held`** — あなたが承認し、まだ早いと言った。もう一度承認するまで、誰にも渡されない。
- **`approved`** — あなたが求めたか、エージェントの提案をあなたが承認した。まだ `spec.md` には
  入っていない。モードは `build`(作る)か `record`(書くだけ)。
- **`specified`** — planner が `spec.md` に書き込み、仕様がその項目を id(`BL-3`)で名指ししている。
  ここから先は、スプリントのループと final assessment が受け持つ。判断で取り除くことはもうできず、
  変更したければ新しい項目を追加する。
- **`rejected`** — あなたが却下したか、自分の項目を取り下げた。

**承認済みの項目は、スプリントの境目で、仕様を通ってプロダクトに届きます。承認することと、仕様に
書き込むことは、別の段階です。** 承認はいつでもできます。仕様が改訂されるのは、スプリントのループの
途中にある run で各スプリントの contract を作る前と、完了した run に対してあなたが
`/crystal-harness:build` を実行したときだけです。final assessment が自分から改訂を始めることは
ありません。`backlog.py pending` が承認済みの項目を、それぞれのモードと「スプリントが必要な項目が
あるか」とともに `sprints/NN/backlog-items.json` に書き出します。新しい planner が、仕様とこの
ファイルを渡されて `spec.md` を改訂します。項目の振る舞いと失敗パスをそれぞれふさわしい節に書き、
作る項目には、末尾にその項目の id を付けた feature ordering の新しいエントリを加えます。書くだけの
項目にはエントリを作りません。エントリはどれも、スプリントを切り出して実装するものだからです。
エントリがあれば `backlog.py specified` が拒否します。既存のエントリの番号は決して振り直しません。
実装済みのスプリントはその番号で知られているからです。項目を膨らませるのは、実装でき、採点できる
ようになるところまでです。すでに実装済みの仕様では、変えた行はどれも、final assessment が
プロダクトに守らせる行になるからです。そのあと `backlog.py specified` は、`spec.md` が id を
名指ししていない項目を「仕様に入った」と記録することを拒否します。2回目も漏れていれば run は
止まります。そこから先は、いつもどおり feature ordering からスプリントが切り出され、final assessment は
その時点の仕様を採点します。仕様は、プロダクトが何であるかを述べる唯一の文書であり続けます。
contract の中にしかない要件は、決して評価されないからです。

意図的にやらないことが2つあります。

- **進行中のスプリントは決して変えない。** スプリントの途中で承認された項目は、次の境目を待つ。
  contract は受諾されたら変えられず、目標が動いたスプリントは採点できないから。
- **境目で承認を求めて止まらない。** 項目を承認したのはあなたである。スプリントのたびにもう一度
  止まると、人が付いていない run が、すでに下された判断のために立ち往生する。代わりにあなたが
  受け取るのは、直後のスプリントの報告である。そこには、書き込まれた項目、それが feature ordering の
  どのエントリになったか、どの項目も触れていないのに planner が変えた仕様の箇所、そのラウンドの
  エージェントがあなたに残した提案の件数が載る。

**`done` になった run は、閉じたわけではありません。** `done` は final assessment が pass したという
意味で、作るものがもう残っていないという意味ではありません。項目を追加して、もう一度
`/crystal-harness:build` を実行してください。項目を仕様に書き込み、新しいスプリントを回し、
プロダクト全体をもう一度評価します。これは新しい final assessment です。その最初のラウンドは
初回の評価ではなく、**pass した final のラウンドに対する再チェック**です。evaluator はそのラウンドの
`SPEC-n` を引き継ぎ、仕様に増えた分の基準を新しく導出し、diff か改訂が触れたものはすべて検証し直し、
残りはテストスイートを根拠に引き継ぎます。すでに pass したプロダクトをゼロから採点すると、最初の
final assessment と同じだけコストがかかり、見つかるのは diff がすでに示していることだからです。
`maxFinalQaRounds` はその final assessment のラウンドだけを数え、その issue は issue の記録の中で
独立した範囲になります(`final-2/B-1`)。承認済みの項目がすべて「書くだけ」なら、同じコマンドは
それらを仕様に書き込んで止まります。スプリントも final assessment もありません。承認済みの項目が
何もなく、あなたが報告した欠陥に open のものもなければ(「あなたが報告する不具合」を参照)、同じコマンドは
run が完了していると伝えるだけで、すでに pass した final assessment をやり直しません。
`/crystal-harness:plan` は、もう run に戻る入口ではありません。ビルドを始めた run を
計画し直すことを拒否します。それをすると、一部ができあがっているプロダクトの上で、run を
スプリント 1 に戻すことになるからです。

### あなたが報告する不具合

欠陥を見つけるのは evaluator だけではありません。プロダクトを使う人も見つけます。ところが、その人には
それを伝える手段がありませんでした。issue の記録が持つのは verdict が挙げたものです。backlog は
入口が違います。backlog は仕様が述べていないことのためのもので、そこに入った項目は仕様を変えます。
欠陥は向きが逆です。どうなるべきかは仕様がすでに述べていて、プロダクトがそれに届いていません。
だから `spec.md` はそのままで、計画も contract も作らず、変わらなければならないのはプロダクトのほうです。
あなたの報告は plan の `reported-issues.jsonl` が持ち、`scripts/reported_issues.py` が管理します。
独立した追記専用のファイルにしているのは、ビルドが動いているかもしれない間に、ループの外から
書き込まれるからです。

`/crystal-harness:issue <what is wrong>` は、いつでも報告を `human/H-n` として記録します。文面は
あなたが書いたとおりに残します。整えることも、手順や原因を書き足すこともしません。evaluator が書く
issue より情報が少なくても、それはあなたの報告だからです。このコマンドが入口で確認するのは1点だけです。
報告が問題にしている振る舞いを、仕様がはっきり「そう動くべき」と述べている場合は、その文を引用して、
どちらにするかを尋ねます。それでも欠陥として記録するか、`/crystal-harness:backlog` で追加するかです。
それ以外は何も判断せず、再現も試みません。それは evaluator の仕事です。

**報告は、次のビルドに一緒に渡されます。** スプリントの最初のビルドの前と、final の各ラウンドの始めに、
`reported_issues.py hand` が open の報告をラウンドの `reported-issues.json` に書き出します。generator は
それらを直すよう指示されます。報告には手順も原因も付いていないことがあるので、まず1件ずつ再現します。
そのラウンドの evaluator は、verdict(`environment.reportedIssues`)の中で、すべての報告について、
何をして何が見えたかを添えて答えなければなりません。

| 結果 | 意味 | 報告がどうなるか |
| --- | --- | --- |
| `fixed` | evaluator がその振る舞いを実際に試し、正しかった。 | `resolved` |
| `present` | まだ直っていない。そのラウンドの blocking issue の1つとして記録され、ラウンドは fail する。 | `open` のまま。修正ラウンドは、ほかの blocking issue と同じように扱う |
| `returned` | generator が直せるものではない。その振る舞いが仕様どおりである、報告が何を指しているのか evaluator に分からない、この検証モードでは試せない、のいずれか。 | 理由を添えてあなたに差し戻され(`returned`)、もう渡されない |

`validate_verdict.py --reported` は、渡された報告を1件でも漏らした verdict と、`present` の報告が
あるままの pass を却下します。以前のラウンドから持ち越すものはありません。報告は、それを渡された
すべてのラウンドで、改めて実際に試します。並列評価では、受け入れ基準を担当する観点が答えます。
チームビルドでは、builder に一覧を渡しません。報告がどの builder のものかを、分担表は定めていない
からです。チームが解散したあと、ラウンドの評価の前に、1体の generator が報告された不具合を
直します。guard は、どちらのエージェントにも、この記録とラウンドに渡された一覧を書かせません。

**報告を解決済みにするのは、evaluator が観測した結果だけです。** generator の申告でも、コマンドでも
ありません。報告を「直った」とするコマンドは、意図的に用意していません。`reported_issues.py list` が、
各報告が今どの状態にあるかを出します。引数なしの `/crystal-harness:issue` と `/crystal-harness:status` が
これを表示し、run は終了時に最初の1行を表示します。

```
4 reported issue(s): 1 open, 1 returned to you, 1 resolved, 1 withdrawn
```

issue や backlog と同じく、状態はどこにも保存しません。記録から導き、ある報告を最後に確認した verdict の
結果が勝ちます。

- **`open`** — 直ったことを誰も示していない。次のビルドに渡される。
- **`returned`** — evaluator が理由を添えてあなたに差し戻した。もう渡されない。その振る舞いが
  仕様どおりなら、backlog を通して変更を求める。何がおかしいのか evaluator に分からなかったのなら、
  何をして何が見えたかを添えて、もう一度報告する。その検証モードでは試せなかったのなら、
  `browserVerification: true` にして、もう一度報告する。もう一度報告すると新しい報告になり、それは
  渡される。差し戻された報告は、evaluator が述べたことの記録として残り、取り下げることもできる。
- **`resolved`** — evaluator がその振る舞いを実際に試し、正しいと確認した。同じスプリントの後の
  ラウンドは、まだ一覧にその報告を持っている。そこで再び `present` と判定されれば、報告は open に戻る。
  resolved になったあとで同じ欠陥をもう一度報告すると、新しい報告になる。欠陥が戻ってきたからである。
- **`withdrawn`** — あなたが取り下げた。引数なしの `/crystal-harness:issue` は、あなたの報告を一覧にし、
  取り下げを記録する。取り下げるのはあなたが言ったときだけで、理由があればそれも記録する。取り下げは
  取り消せず、resolved の報告は取り下げられない。

報告がいつ拾われるかについて、2点あります。

- **スプリントの途中で出した報告は、次に渡すときを待つ。** 進行中のスプリントは、contract を
  変えないのと同じく、渡された一覧をそのスプリントのすべてのラウンドで使い続ける。final assessment の
  最中に出した報告は、final の次のラウンドに渡される。
- **run が `done` になったあとの報告は、pass した final assessment を再開する。** スプリントも
  contract もない。仕様は変わっていないので、計画するものも、一から評価し直すものもない。次の
  `/crystal-harness:build` では、generator 1体が報告された不具合だけを扱い、final のラウンド1回が、
  pass した verdict に照らしてプロダクトを再チェックする。同じ final assessment の中で、同じ `SPEC-n` の
  id を使う。再チェックが fail すれば、いつもどおり修正と再評価のラウンドが続き、`maxFinalQaRounds` は、
  その final assessment が始まってから、または最後に pass してからのラウンドを数える。承認済みで、
  作る backlog の項目も待っている場合、run はどのみちスプリントに戻り、報告はその最初のスプリントに渡される。

### issue ループ

`/crystal-harness:loop` は、プロジェクトの GitHub issue が求めるものを作ります。あなたがラベルを付けた
issue が1件ずつ独立した plan になり、専用の git worktree の中で専用の Claude Code セッションが
ビルドします。複数を同時に、GitHub の issue 依存関係が示す順序で進め、final assessment が pass すると
draft の pull request になります。

```
/crystal-harness:loop            # 自己ペース: 今1回実行し、各回が次の実行時刻を決める
/crystal-harness:loop 30m        # 今1回実行し、以後30分ごとに実行
/crystal-harness:loop once       # 1回だけ実行し、何も予約しない
/crystal-harness:loop status     # 次の回にすることと全ワーカーの状態を表示する。何も変えない
/crystal-harness:loop stop       # 予約を取り消す。実行中のワーカーは担当の issue を最後まで進める
```

繰り返しは Claude Code の `/loop` そのものが担います。このコマンドはラベルを確認したあと、あなたが
指定した間隔と、繰り返す対象としての `/crystal-harness:loop once` を `/loop` に渡します。そのため、
間隔の書き方、丸め方、間隔を省いたときの自己ペース、止め方は `/loop` のものがそのまま当てはまります。
予約はセッションが続いている間だけ有効で、各回はセッションがアイドルのときにだけ始まり、定期的な予約は
30日で失効します。`/loop` が使えない環境(定期タスクが無効、`claude -p`)では、1回だけ実行してその旨を
伝えます。自前のスケジューラから呼ぶ場合も `/crystal-harness:loop once` を使います。

**ラベルが承認です。** plan の仕様は通常、あなたが読むまで待ちます。ここでは承認がもっと手前で1回だけ
行われます。issue に `harness:approved` を付けることが「これを作れ」という意味になり、そこから作った
plan は2度目の停止なしにビルドされます。仕様の未解決の問いと、planner がそれぞれに置いた仮定は plan の
journal に記録され、pull request は最初に仕様を読むよう案内します。使われるのは、ループが issue を
取り上げた時点のタイトルと説明だけです。その後の編集とコメントは読みません。

**順序は、あなたが GitHub 上で宣言したものです。** ほかの issue に「blocked by」とされた issue は、
その相手が completed として閉じられてから取り上げます。ループが作った issue なら、その pull request を
あなたがマージしたときです。したがって依存の連鎖は1件ずつ順に、前の成果をすでに含む base から
ビルドされ、互いに依存しない issue は同時にビルドされます。ループが読むのは GitHub の issue 依存関係
だけです。issue の文面から依存を推測することも、マージされていないブランチの上に積むこともしません。
「not planned」で閉じられた依存先は、何も解放しません。その回の報告が名指しするので、依存関係か
ラベルをあなたが外してください。

ループの現在地は GitHub 上のラベルで保持します。あるブランチからは、別のブランチで何が起きたかが
分からないからです。

| ラベル | 付ける人 | 意味 |
| --- | --- | --- |
| `harness:approved` | あなた。ループにはこれを付ける手段がない | この issue を作る |
| `harness:in-progress` | ループ | 取り上げ済み。ワーカーが `harness/issue-<n>` で plan をビルド中 |
| `harness:review` | ループ | plan が pass し、draft の pull request が開いている |
| `harness:blocked` | ループ | この issue は止まり、あなたを待っている |

役割は3つあり、どれも同じコマンドです。

| 役割 | 動く場所 | すること |
| --- | --- | --- |
| **dispatcher** | あなたのセッション。ループの各回 | `scripts/issue_loop.py dispatch` を実行して報告する。何もビルドせず、あなたがいるブランチも切り替えない |
| **worker** | その issue の worktree で `claude -p "/crystal-harness:loop work <n>"` | issue を計画し、ビルドのループをすべて回し、draft の pull request を開くか issue を blocked にして終了する |
| **refresher** | 同じ worktree で `claude -p "/crystal-harness:loop refresh <n>"` | 開いている pull request の下で base ブランチが動いたとき、base を取り込み、プロジェクトのテストを実行し、push するか blocked にする |

dispatcher の1回は、実行中のセッションが `maxParallel`(デフォルト 5)より少ない間、次の順で進みます。
ブランチが base より遅れている pull request に refresher を付ける。ワーカーがいなくなった進行中の
issue にワーカーを戻す。開いた依存のない承認済み issue に、古い順に、base から worktree を作り、
取り上げ、ワーカーを付ける。空きの有無にかかわらず、pull request がマージされた issue は閉じ、
その worktree を取り除きます。

**worktree とセッション。** worktree は同じリポジトリのもう1つのチェックアウトで、リポジトリの隣の
`<リポジトリ名>-worktrees/issue-<n>` に置きます(`worktreeDir` で変えられます)。それぞれが自分の
作業ツリーと自分の `.harness/` を持つので、2つのビルドがファイルを共有することはありません。共有するのは
マシンです。アプリケーションのポートが使われていたら、そのビルドは別のポートで自分の分を起動します。
セッションの記録とログは `<git ディレクトリ>/crystal-harness/workers/` にあります。コミットされることはなく、
どのチェックアウトからも同じものが見えます。`/crystal-harness:loop status` が一覧を出します。

**パーミッションモードは、あなたが一度だけ決めます。** ワーカーは無人のヘッドレスセッションで、
そのモードが確認を求めるはずの操作はすべて拒否されます。そのため
`harness.issueLoop.workerPermissionMode` にデフォルトはなく、base ブランチの `config.json` に `auto`、
`acceptEdits`、`dontAsk`、`bypassPermissions` のいずれかが書かれるまで、ループは何も始めません。
最初の `/crystal-harness:loop` が尋ねます。

**2つの pull request が出会うとき。** どの plan も `.harness/plans.json` に自分を追加するので、
pull request を1つマージした時点で、残りはそのままではマージできなくなります。これを refresher が
処理します。`scripts/issue_workers.py sync` が base をブランチに取り込み、両方の plan をすべて含み、
そのブランチ自身の plan を current にした `plans.json` を作り直します。2つのブランチがそれぞれ plan を
足しただけなら、それは衝突ではありません。続けて、マージ後のツリーでプロジェクトの `build` と `test` の
コマンドを実行します。通れば、そのマージを pull request に push します。ほかのファイルで衝突するか、
テストが落ちたら、該当のファイル名か失敗の出力を添えて issue を blocked にします。2つの変更の
どちらを譲らせるかは、無人のセッションが決めることではないからです。refresh では evaluator を
動かしません。前の plan が作ったものはプロジェクトのテストスイートが守る、という plan 間の既存の規則を
そのまま使います。テストのコマンドがないプロジェクトでは、マージは未検証のまま push され、refresher が
その旨を伝えます。

**blocked が止めるのは、その issue だけです。** 停止ルール、衝突、refresh でのテスト失敗、マージせずに
閉じた pull request、3回起動しても終わらなかったワーカー。いずれの場合も、issue に `harness:blocked` が
付き、理由がコメントされ、それに blocked by とされている issue は待ちます。ほかの issue はすべて
進みます。続け方はコメントに書かれます。ブランチで作業し、`harness:blocked` を外して、コメントが
名指しするラベルを付け直してください。

スクリプトを通らない近道はありません。どのコマンドも `gh`、`git worktree`、`claude` を直接呼びません。
`issue_loop.py` は `gh api` だけで GitHub とやり取りし、状態が許さない操作を拒否します。誰も承認して
いない issue、完了していない plan や別の issue から始めた plan の pull request、plan のアイデアとしては
長すぎる issue(切り詰めることはしません)がそれに当たります。

必要なものは、認証済みの GitHub CLI と `claude` CLI、そして `.harness/` をすでに含み、進行中の plan が
ない base ブランチです。`/crystal-harness:init` はプロジェクトを作業ブランチに置くので、先にそれを
マージしてください。pull request をマージする前に何かを変えたいときは、その issue の worktree で
`/crystal-harness:issue` か `/crystal-harness:backlog` を使い、`/crystal-harness:build` を実行します。
その plan は普通の plan です。

強制されていない点と、まだ測っていない点: リポジトリで issue にラベルを付けられる人なら誰でも承認
できます。あなた自身の GitHub トークンで動くものもそこに含まれます。あなたがラベルを付けてからループが
取り上げるまでの間に編集された issue は、編集後の内容でビルドされます。セッションが5つあれば、
トークンは5倍の速さで減ります。アカウントの使用量上限に達するとセッションはビルドの途中で終わり、
次の回がもう一度起動します(最大3回)。また、ワーカーは対話セッションではないので、`teamBuild` は
ワーカーの中では効きません。

### 再発した issue の診断

デフォルトはオフ(`diagnoseRecurringIssues: false`)です。ループはもともと、2回目の修正に入る
generator に「パッチは失敗した、アプローチを変えよ」と伝え、3回目で人間のために止まります。
この機能はその間に入ります。blocking issue が一度戻ってきたら、コードにもう一度触る前に、
プラグインの `diagnose` workflow が原因を突き止めます。

パッチが失敗するのは、たいてい原因を当て推量したからです。そして最初にもっともらしく見えた説明が、
全員の頭に残り続けます。そこで8体の `harness-investigator` を、意図的に互いから切り離します。

1. **証拠** — 1体が issue を再現し、見えたものを説明抜きで記録する。最後の段階まで、アプリを
   動かしてよいのはこの1体だけ。
2. **仮説** — 3体が、*種類*の異なる原因について最も強い主張を組み立てる。データが違う(`state`)、
   制御の流れが違う(`wiring`)、報告のほうが違う(`premise`)の3つで、互いの成果は見ない。
   各自、これまでの修正がなぜ失敗したはずかを説明し、自分の仮説を沈めうる実験を1つ挙げる。
3. **反証** — さらに3体が、仮説を1つずつ崩しにかかる。
4. **診断** — 1体が、生き残った仮説の実験を実行し、根本原因、修正が変えなければならないこと、
   直ったと分かる方法を書く。確信度は、決して切り上げないよう指示されている。

調査役は読んで動かすだけです。guard が書き込みをラウンドの `diagnosis/` に限ります。修正は
あくまで generator の仕事で、generator には診断だけが渡されます。ハーネスの中で最も高価な
単一の手順ですが、動くのは、すでに修正1回分のコストを使った issue に対してだけです。

### 引き継いだ欠陥と不安定なテスト

小さなルールが2つあります。どちらも、失敗の出どころを見誤らないためのものです。

`/crystal-harness:plan` は、plan が始まった時点のコミットを記録します(0.23.0 より前に始めた run では `/crystal-harness:init` が記録していました)。原因がそのコミットから
変わっていない欠陥には `preExisting` の印が付きます。リグレッションではなく、引き継いだものという
意味です。この印は割引ではありません。issue が blocking になる条件は変わらず、final assessment では
仕様がその振る舞いを約束している限り blocking です。変わるのは、欠陥の読み方と直し方であって、
数えるかどうかではありません。

ときどき落ちるテストには原因があります。generator は、sleep、リトライ、タイムアウトの延長で
テストを通すことを禁じられています。evaluator はスイートを1回だけ実行し、2回目で通るスイートは
落ちているものとして扱います。テスト変更レポートは、ラウンドがテストに追加した sleep とリトライを
すべて列挙するので、evaluator は1つずつ確認できます。

### チームビルド

デフォルトはオフ(`teamBuild: false`)です。オンにすると、スプリントの最初のビルドを、最大
`maxBuilders` 体の generator が同時に進めます。それぞれが `builder-<名前>` という名前の agent team の
teammate です。1つの作業ツリーに generator が2体いると衝突します(ハーネスが普段1体ずつ動かすのは
そのためです)。そこでチームビルドは**分担表(split plan)**がある場合に限って行い、その取り決めのうち
スクリプトで検査できる部分は、頼むのではなく検査します。

1. generator 1体が単独で `split.json` を書く。builder ごとの担当範囲(`scope`)と担当パス(`owns`)、
   そして builder 間の**固定インターフェース**(ルートとペイロードの形、テーブル名、終了コードなど)を
   定める。こうしておけば、誰も他人のコードができるのを待たずに済む。作業に分け目がなければ builder
   1体の分担表を書き、ビルドは通常どおり generator 1体で進む。
2. `scripts/team_build.py validate` が、2体の担当パスが重なっている分担表、判定できないワイルドカードを
   使った分担表、複数の builder がいるのにインターフェースを何も固定していない分担表を却下する。
3. builder が動く。担当範囲の guard が、各 builder を自分の担当パスに留める。それ以外への書き込みは
   拒否され、builder は担当者に依頼するよう促される。自分を縛る分担表を builder が書き換えることは
   できない。
4. builder は `team_build.py commit` を通してコミットする。このスクリプトは、ロックを取ったうえで、
   コミットする builder の担当パスだけをステージする。`git add`、`commit`、`stash`、`reset`、
   `checkout` とその仲間は builder には拒否される。どれも作業ツリー全体に作用し、他の builder が
   編集している最中だから。
5. builder が止まったら、`team_build.py check` が、分担表で許されていないもの(未コミットの作業、
   誰の担当でもないのに変更されたパス、欠けているレポート)を、直せる builder 宛てに列挙する。
   続いて `team_build.py report` が、builder 自身のレポート(`reports/builder-<name>.md`)を、
   evaluator が読む `build-notes.md` にまとめる。

QA で fail した後の修正は分担しません。対象は少数の blocking issue なので、今までどおり generator
1体に任せます。builder はラウンドをまたいで使い回さないので、ハーネスのコンテキストリセットの原則は
保たれます。

これを安全にするために、1つ塞いだ穴があります。hook に届くのは、teammate が起動された元の
エージェント種別ではなく、リードが付けた**名前**です。guard は種別で役割を見分けるので、任意の名前で
起動された generator は guard から見えません。そこで、誰にどんな名前を付けてよいかを2つ目の hook が
決めています。`harness-generator` に付けてよい名前は、有効な分担表にある builder `x` に対する
`builder-<x>` だけで、`harness-evaluator` には名前を付けられません。この hook は `teamBuild` がオフでも、
agent teams を有効にしている人すべてに関係します。

チームビルドには agent teams(`CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`)が必要です。実験的機能で、
対話セッションでしか動きません。有効でない場合、ビルドは1行でそう伝えて generator 1体で進みます。

### 並列評価

デフォルトはオフ(`parallelEvaluation: false`)です。オンにすると、1体の evaluator がすべてを見る
代わりに、**観点(lens)**ごとに `harness-evaluator` を1体ずつ立ててラウンドを採点します。

| 観点 | やること | 採点する観点 |
| --- | --- | --- |
| `tests` | ビルドし、スイートを実行し、`test-changes.json` を確認する | なし |
| `api` | API を叩き、データストアを読む。ブラウザなしのときは受け入れ基準も担当する | product depth、functionality |
| `screen` | Playwright で画面を操作する。`browserVerification: true` のときだけ存在し、そのとき受け入れ基準を担当する | product depth、functionality、design、originality、craft |
| `code` | diff と `codex-review.md` を読む | code quality |

実行するのはプラグインの `evaluate` workflow です。`code` を、`tests` → `api` → `screen` の列と
並行して走らせます。アプリを動かす観点を意図的に直列にしているのは、ポートとデータストアを共有する
からです。別の観点がレコードを作った直後に「空の状態」の確認が失敗しても、それは偽の失敗です。
したがってこのモードで得られるのは、所要時間の短縮よりも、観点ごとの集中と「もう一度見る目」です。
ラウンドあたりのエージェント数は増えます。

受け入れ基準を担当する観点(ブラウザがオンなら `screen`、そうでなければ `api`)が、あなたが報告した
欠陥にも答えます。2つ目の観点が答えると、そのラウンドの verdict は出ません。

結果をモデルが統合することはありません。各観点はラウンドの `lenses/` の下に自分の verdict ファイルを
書き、`scripts/merge_verdicts.py` が、部分より厳しくなる方向にしか働かない規則で、ラウンドの
`verdict.json` と `qa.md` を作ります。

- 2つの観点が同じ観点を採点したら、**低いほう**の点を採る
- すべての観点の blocking issue をすべて残す
- **すべての**観点が自分の担当分を pass したときだけ、ラウンドは pass
- 観点のファイルが欠けている、形式が壊れている、内容が自己矛盾している、別のラウンドや別のコミットの
  ものである、のいずれかなら**verdict は出ない**。スクリプトは exit 2 で終わり、何も書かない

最後の規則は、ブラウザが応答しなかったときの `degraded` モードと同じ考え方です。設定された範囲より
少ししか測れなかったラウンドを、verdict として読ませてはいけません。

`reproduceBlockingIssues: true` のとき、workflow は続けて、blocking issue を1件ずつ新しい evaluator に
渡します。渡すのは再現手順と期待される振る舞いだけで、観点側のメモも原因も渡しません。同じ失敗が
見えたかどうかが、issue に記録されます。これは注記であって、ふるいではありません。誰も再現できなかった
issue も blocking のまま残り、ラウンドは fail のままです。変わるのは停止ルールです。generator も
再現できなければ、独立した2者が再現に失敗したことになるので、ループは2回目の修正に進まず人間に聞きます。

デフォルトがオフなのは、ここにある他のデフォルトと同じ理由です。1体の evaluator が見逃すものを各観点が
どれだけ見つけるのか、まだ測れていません。観点と再現はそれぞれ台帳の1エントリになるので、同じ仕様に
対してオンで1回、オフで1回走らせれば、コストに見合うかを比べられます。

### 独立レビュー

[`codex`](https://github.com/openai/codex-plugin-cc) プラグインがインストール済みで認証も済んでいれば、
オーケストレーターは各ラウンドで generator が終わってから evaluator を起動するまでの間に、そのラウンドの
diff のレビューを実行し、`codex-review.md` をラウンドのディレクトリに書き出します。

これがあるのは、evaluator が generator からいくら切り離されていても、Claude が書いた diff を Claude が
読んでいることに変わりはないからです。別ベンダーのモデルによるセカンドオピニオンは、CLI の呼び出し
1回分のコストで済み、その先入観を一切共有しません。

意図的に、合否の**ゲートにはしていません**。

- evaluator はこのファイルを Code quality の判断材料の1つとして読む。
- 指摘はすべて「コードで確認すべき主張」として扱い、確認できたものと却下したものを `qa.md` に記録する。
- 確認できなかった指摘が blocking issue になることはない。
- このファイルの内容で「機能が動く」ことを立証することはできない。読むことが増えるだけで、読むことは
  検証ではない。

verdict の決まり方は、codex があってもなくても同じです。

検出は実際に動くかどうかで行います。ハーネスはプラグインの `codex-companion.mjs` を探し、準備が
できているかを問い合わせます。インストール済みでもログインしていなければ「なし」とみなします。
`"auto"` なら、codex がないときは1行知らせてラウンドを続けます。それを知りたいなら
`codexReview: true` に、実行したくないなら `false` にしてください。所要時間は他の部品と同様に台帳に
記録されるので、好みではなく証拠に基づいて評価し、外すかどうかを決められます。

## 再開

run は `/clear`、クラッシュ、別のマシンへの移動を乗り越えられるように設計しています。

```
/crystal-harness:resume
```

`state.json` → `handoff.md` → `config.json` → `spec.md` → 現在のラウンドの成果物、の順に読みます。
次のような不整合があれば続行を拒否します。

- handoff がない
- handoff のフェーズが state と食い違っている
- `lastGoodCommit` が `HEAD` の祖先ではない
- `phase: "blocked"` である

問題がなければ、final assessment に pass 済みかどうか、backlog にあなたの承認を待っているものがあるか
どうか、あなたが報告した欠陥に差し戻されたものがあるかどうかも含めた再構築のサマリーを表示し、
あなたの選択を待ちます。

`journal.md` は、状態の再構築には意図的に*使いません*。人間向けのログで、すでに覆った決定も含んでいる
からです。

## モデルの進化に合わせて何を外すか

ここにある部品はどれも「モデルが単独ではできないこと」についての前提を形にしたもので、その前提は
いずれ古くなります。元記事の v2 では、モデルが2時間以上一貫したセッションを保てるようになった時点で、
スプリントという仕組みが不要になりました。このプラグインは、それでもスプリントを残しています。
スプリントはすべての run の作り方そのもので、フラグで外すものではないので、以下の一覧には入れていません。
以下は、すでに外したもの、まだ外していないもの、それぞれの根拠です。やることリストではありません。

**印象ではなく台帳を使ってください。** `/crystal-harness:status` でトークン、所要時間、エージェント別の
割合が分かり、ラウンドごとのスコアを見れば、ラウンドを重ねることにまだ意味があるかが分かります。
将来新しいモデルが出たら、部品を1つずつ外し、次の run の final assessment を前回と比べてください。

**1. ブラウザ検証 — デフォルトですでにオフ(`browserVerification: false`)。**
これはモデルの能力についての賭けではなく、コストについての判断です。また、この一覧の中で唯一、
「カバーが不要になったから」ではなく、意図的にカバー範囲を*削る*項目です。

ブラウザはハーネスの中で最も高価な道具であり、何にも配線されていないコントロールを捕まえられる唯一の
道具でもあります。ビルドを「間違って見える」ではなく「間違っている」ものにする欠陥は、API・
データストア・テストスイートですべて見つかります。ほとんどのラウンドで問題になるのは後者なので、
デフォルトはオフです。

*オンに戻すべき信号:* プロダクトの価値がインターフェースにある、ラウンドの失敗がエンドポイントより
画面に集中している、出荷直前である。本物のプロダクトの final assessment では、少なくとも1回は
インターフェースを見るべきです。

**2. モデルが単独でこなせるタスクでの evaluator — `useEvaluator: false`。**
デフォルトではまだオンです。10項目の仕様に対する実際の run の結果も、オンのままにすべきだと
示しています。generator のセルフチェックは最初の修正を正しいと判断しましたが、その修正が気づかないうちに新しいリグレッションを
2件生んでいたことを捕まえたのは evaluator だけでした。これこそ、この部品が捕まえるために存在する
失敗であり、古いモデルだけでなく Opus 5 でも起きました。

**evaluator がコストに見合うのは、タスクがモデルの単独で確実にこなせる範囲を超えているときだけです。**
その run では、少なくとも状態を持つ複数画面の UI については、その境界がまだ evaluator の不要な側に
移っていないことが分かりました。

*移ったと分かる信号:* 台帳で evaluator が大きな割合を占める一方で、verdict が blocking issue なしの
`pass` で何回も続き、evaluator が挙げる non-blocking issue が generator の report にすでに書かれている。

**3. planner。** 上の2つより長く必要な部品です。スコープ不足は、モデルの能力ではなく「プロンプトが何を
求めたか」の失敗だからです。フラグはありません。外すなら、`/crystal-harness:plan` を使うのをやめて
`spec.md` を自分で書いてください。その場合 planner が動くのは、backlog に仕様へ書き込む承認済みの
項目があるときだけになります。

*外してよい信号:* spec をほとんど手直ししていない。1行のアイデアをそのまま渡された generator が、
planner が出すのと同じ機能一覧を作る。

**4. final assessment — 最後まで残してください。** generator が作成に一切関わっていない基準で採点する
唯一のチェックです。コストは、最初のラウンドで pass すれば run ごとに evaluator 1回分です。fail した
ラウンドごとに修正と再評価が1回ずつ加わり、`maxFinalQaRounds` が上限になります。backlog によって
仕様が増えた run が新しいスプリントのあとで払うのは、再チェック1回分です。ゼロからの2回目の
final assessment ではありません。項目が「書くだけ」なら、何も払いません。run が完了したあとで
報告された欠陥では、このコストはかかりません。かかるのは、すでに pass した final assessment の
修正1回と再チェックのラウンド1回です。

**以上すべてについての注意: n = 1 です。** 仕様1つ、run 1回、モデル1つの結果にすぎません。この
プラグインが出荷時に変えたデフォルトを自分のプロジェクトで信用する前に、この節を読み返すだけでなく、
同じ種類の比較を自分で回してください。

**5. 成果物のプロトコル — 残してください。** `handoff.md`、`state.json`、ファイルベースの約束事は、
モデルの弱点を補うためのものではありません。クラッシュ、`/clear`、新しいセッション、別のマシンを
run が乗り越えるための仕組みです。コンテキスト長が伸びても古くなりません。

**診断 — オフです。おそらく、これらの中で最後までデフォルトにならない機能です。**

*オンにしてよい信号:* 同じ issue で3回 fail して `blocked` で終わる run があり、2回目と3回目の
修正が1回目の変形だった。

*コストに見合っていない信号:* 診断の確信度が `low` で返ってくる。または、evaluator がすでに
verdict に書いていた原因を、診断がそのまま挙げている。

**チームビルド — これもまだオンにしていません。理由は同じです。**

*オンにしてよい信号:* プロダクトに本当の分け目があり、スプリントの最初のビルドが run の中で最も
時間のかかる部分になっている。

*オフに戻す信号:* 台帳で builder の合計が、同程度の仕様を generator 1体で作ったときを大きく上回る。
または、evaluator の最初のラウンドが、分担表が引いた境界で欠陥を見つけ続ける。

**並列評価 — まだオンにしていません。証拠で決めてください。** 並列評価とチームビルドは、ここにある
部品の中で、外されるのを待つのではなく後から足したものなので、オフの状態で出荷しています。

*オンにしてよい信号:* 1体の evaluator のラウンドが、特定の領域(API、テスト、コード)の欠陥を
見逃し続け、後のラウンドや人間がそれを見つけている。

*オフに戻す信号:* 台帳では各観点の合計が1体の evaluator の何倍ものコストになっているのに、統合された
verdict が、同じビルドに対して1体の evaluator が返すものと変わらない。

**6. ルーブリック — 残して、較正し続けてください。** 古くなるのは仕組みではなく較正です。出力の品質の
底上げが進むにつれて、かつては妥当だった Originality の 3 は 2 になります。定期的に、自分の最近の出力と
突き合わせて `calibration-examples.md` を読み直し、アンカーを動かしてください。

正直にまとめると、モデルの限界を補う部品は、その限界がなくなるにつれて削除すべきです。*プロセス*を
形にした部品、つまり「記憶の単位としてのファイル」と「作者ではない採点者」は削除すべきではありません。

## 元記事との違いとその理由

- **Functionality の閾値を、design や originality と同じ 4 にしている。** 元記事は craft と
  functionality *より* design quality と originality を重視していた。その重み付けは純粋な
  フロントエンドデザインのループには合うが、フルスタックのビルドでは、動かないアプリは他の何でも採点
  できない。重み付けは代わりに、craft と code quality を 3 にすることで表現している。
- **観点は4つではなく6つ。** 元記事は、フロントエンドデザイン用(design quality、originality、craft、
  functionality)とフルスタック用(product depth、functionality、visual design、code quality)で、
  別々の4観点のルーブリックを使っていた。このハーネスはフルスタックのビルドを対象にしているので、
  両方の和集合を採用している。どちらを削っても、元記事が捕まえたと明言している失敗の種類を失うから。
- **修正の予算に上限がある。** 元記事のフロントエンドのループは 5〜15 回反復し、最良の結果は10回目に
  出た。このハーネスのデフォルトはスプリントあたり 5 回、final は 5 ラウンドで、アプローチを変えずに
  同じ issue が再発すれば早めにエスカレーションする。元記事の「後半の反復で化ける」可能性を多少捨てて、
  行き詰まったループで run を燃やさないことを選んでいる。元記事と同じ挙動にしたければ
  `maxRevisionsPerSprint` を上げてほしい。

## ディレクトリ構成

```
../.claude-plugin/marketplace.json   # リポジトリ直下のマーケットプレイス定義。"./crystal-harness" でここを指す
crystal-harness/
├── .claude-plugin/plugin.json
├── agents/{harness-planner, harness-generator, harness-evaluator, harness-investigator}.md
├── commands/{init,plan,build,qa,resume,status,rules,backlog,issue,loop}.md
├── skills/
│   ├── harness-protocol/SKILL.md        # .harness/ の約束事、2つの JSON Schema、handoff テンプレート、台帳
│   ├── evaluation-lenses/SKILL.md       # 4つの観点、観点ごとの verdict ファイル、issue の再現
│   ├── team-build/SKILL.md              # 分担表と、builder の teammate が従うルール
│   ├── sprint-contract/SKILL.md         # 固定するインターフェースと、テスト可能な受け入れ基準
│   └── qa-rubric/
│       ├── SKILL.md                     # 6観点、アンカー、閾値、verdict.json のスキーマ
│       └── references/calibration-examples.md
├── workflows/
│   ├── evaluate.js                      # 並列評価: 観点ごとに evaluator 1体、続いて issue の再現
│   └── diagnose.js                      # 再発した issue: 証拠、3つの仮説、反証、診断
├── hooks/hooks.json
├── scripts/
│   ├── guard_harness_artifacts.py       # PreToolUse hook が実行する担当範囲のポリシー
│   ├── inject_harness_context.py        # ここに run があるとき SessionStart で通知する
│   ├── ledger.py                        # コスト台帳: SubagentStop hook、codex 分の追記、集計(エージェント別・ラウンド別・ステップ別、経過時間の内訳)
│   ├── round.py                         # QA ラウンド前後の機械的な手順: 前に集める証拠、後の verdict の検証と記録
│   ├── settings.py                      # config.json がラウンドに求めること: ブラウザを使うラウンド、contract レビュー、ステップごとの effort とモデル
│   ├── test_changes.py                  # ラウンドがテストに何をしたか: 削除、skip、コマンドの差し替え
│   ├── merge_verdicts.py                # 観点ごとの verdict → 1つの verdict.json + qa.md。無理なら何も出さない
│   ├── team_build.py                    # 分担表: 検査、有効化、builder ごとのコミット、後始末の検査、名前のゲート
│   ├── returned_files.py                # 差し戻されたファイル: SubagentStop での保存、place、notes-path
│   ├── rules.py                         # issue の記録、各 issue のその後、スプリントに渡す既知の issue、ルールの候補、承認済みルール、diff が当たるルールの判定
│   ├── backlog.py                       # 仕様にまだ書かれていないこと: 人間が追加した項目、エージェントが残した提案、人間の判断、planner に渡す一覧、spec.md が各項目を名指ししているかの確認
│   ├── issue_loop.py                    # issue ループから見た GitHub(`gh api` 経由): dispatcher の1回(依存関係、同時実行数、refresh)、承認済み issue の取り上げ、draft の pull request、blocked、ラベル
│   ├── issue_workers.py                 # issue ループの worktree とセッション: issue ごとの worktree、ヘッドレスのワーカーとその記録、停止、plans.json を欠かさずに base を取り込むマージ
│   ├── reported_issues.py               # 人間が報告した欠陥: 本人の言葉のままの報告、ラウンドに渡す open の報告、各 verdict の判定、取り下げ、各報告の現在の状態
│   ├── validate_verdict.py              # verdict.json のスキーマ + モードごとに pass が意味してよいこと
│   ├── validate_contract.py             # contract.md の基準数の上限、スコープの大きさ、ID の整合性、既知の issue の扱いの明記
│   ├── codex_review.py                  # codex プラグインを探し、diff をレビューし、codex-review.md を書く
│   ├── plan_paths.py                    # plan のディレクトリの解決。ほかのスクリプトと guard がすべてここを通る
│   ├── plans.py                         # plan: 空の索引の作成、現在の plan、一覧、新しい plan の開始、0.23.0 より前の run の移行
│   ├── test_guard.py
│   ├── test_validate_verdict.py
│   ├── test_validate_contract.py
│   ├── test_codex_review.py
│   ├── test_ledger.py
│   ├── test_test_changes.py
│   ├── test_merge_verdicts.py
│   ├── test_team_build.py
│   ├── test_rules.py
│   ├── test_backlog.py
│   ├── test_plans.py
│   ├── test_reported_issues.py
│   ├── test_issue_loop.py
│   ├── test_returned_files.py
│   ├── test_round.py
│   └── test_subagent_filenames.py
├── .mcp.json                            # Playwright MCP
└── README.md
```

## ライセンス

MIT.

## テスト

```bash
python3 crystal-harness/scripts/test_guard.py
python3 crystal-harness/scripts/test_validate_verdict.py
python3 crystal-harness/scripts/test_validate_contract.py
python3 crystal-harness/scripts/test_codex_review.py
python3 crystal-harness/scripts/test_ledger.py
python3 crystal-harness/scripts/test_test_changes.py
python3 crystal-harness/scripts/test_merge_verdicts.py
python3 crystal-harness/scripts/test_team_build.py
python3 crystal-harness/scripts/test_rules.py
python3 crystal-harness/scripts/test_backlog.py
python3 crystal-harness/scripts/test_plans.py
python3 crystal-harness/scripts/test_reported_issues.py
python3 crystal-harness/scripts/test_issue_loop.py
python3 crystal-harness/scripts/test_returned_files.py
python3 crystal-harness/scripts/test_round.py
python3 crystal-harness/scripts/test_subagent_filenames.py
```

フレームワークも依存ライブラリも不要です。

**担当範囲の guard に 169 ケース**: Claude Code が実際に送ってくる名前空間付きの `agent_type`、
2つの拒否ポリシー、両エージェントを拒否する `codex-review.md` と `test-changes.json` の行、
観点ごとのファイル、コスト台帳、自分の担当パスに留められ作業ツリー全体に効く git コマンドを
禁じられた builder、自分の調査結果だけを書ける調査役、プロジェクトルール、
どちらのエージェントも書けない backlog の記録と planner に渡す一覧、同じくどちらも書けない、
人間が報告した欠陥の記録とラウンドに渡すその一覧、各エージェントが自分の名前の
ものだけを書ける提案ファイル、
`build-notes.md` と旧名 `report.md` の両方で守られる generator の報告、`reports/builder-<name>.md`
だけを書ける builder の報告、どのエージェントも書けない captures、
2つの抜け道(`..` によるディレクトリ遡りと `.harness/` 内に仕込んだシンボリックリンク)、大文字小文字の
同一視、Bash の経路、正当な書き込みすべて、2つの fail-closed の経路。

**verdict の validator に 81 ケース**: スキーマ、弱められたテストスイートは持ち越しの pass を
すべて無効にするという規則、当たったプロジェクトルールをすべて報告するという規則、
人間が報告した欠陥のすべてに答えるという規則(答えは1回だけで、証拠を伴うこと。まだ残っている報告は
同じ verdict の blocking issue を指し、pass の下には決して置かれないこと)、そして各検証モードで `pass` が意味してよいことについての
全ルール。headless で `null` にしなければならない3観点、headless の pass がその免除と引き換えに満たす
べき条件、閾値そのもの、degraded のラウンドは絶対に pass しないこと。

**codex レビューの補助スクリプトに 14 ケース**: 偽の companion を相手にするので Codex CLI は不要。
exit code の約束事を両方向から確認する。
- レビューとして数えるのは、応答に codex のブロックがあり、status がちょうど 0 で、実際のレビュー内容が
  あるときだけ。失敗・空・解析不能・バージョン不一致の応答は何も書かずに exit 1 する。
- 0 以外で終わった場合は、前のラウンドの残りファイルが今回のラウンドの証拠として読まれる前に必ず消す。

**contract の validator に 29 ケース**: デフォルト値と設定値それぞれについて、基準数の上限ちょうど・
超過・未満、セクションの欠落や空、ID の重複、スコープ 3〜7 の範囲、コードフェンス内の例を数えないこと、
contract に存在しない ID を参照する amendment や修正メモ。そして、スプリントに渡された既知の issue の
扱い(書き漏らし、渡されていない issue、存在しない基準での引き受け、理由のない見送り)。

**テスト変更レポートに 24 ケース**: スイートを薄くする方法のそれぞれ(ファイルの削除、ケースの削除、
skip、`.only`、`xfail`、テストコマンドの差し替えや削除、テストのツリー外へのリネーム)と、警告を
出してはいけない正当な変更のそれぞれ。

**verdict の統合に 56 ケース**: 2つの点のうち低いほうが残ること、すべての issue が残ること、1つの
観点の fail がラウンドを fail にすること、再現結果は issue に注記されるだけで issue を消さないこと、
報告された不具合への答えは、受け入れ基準を担当する観点からだけ採り、ほかの観点からは採らないこと、
`browserVerification: "final"` が final のラウンドでは screen の観点を求め、スプリントでは求めないこと。
加えて、観点の欠落から別コミットを採点したファイルまで、統合そのものを拒否する20通りあまり。

**ラウンドの手順と設定に 74 ケース**: `browserVerification` の値ごとに、どのラウンドがブラウザを
使うか。「ブラウザなし」と読まずに拒否する値のすべて。ステップごとの effort とモデルの、デフォルトと
不正な書き方のそれぞれ。QA の前に集める証拠、差分のない final のラウンドで古いレポートを消すこと、
codex が使えなくても手順が失敗しないこと。却下された verdict(不正なもの、無いもの、別スプリントの
もの)が issue の記録にも `state.json` にも何も残さないこと。blocking issue を verdict ごとに1回だけ
数え、再発しなければ落とし、同じ verdict を2度記録しても2度は数えないこと。各停止ルールが、
当てはまるときにだけ出力されること。

**チームビルドに 60 ケース**: 2体の担当パスが重なりうるすべての形、分担表で使えないパスの書き方、
1体の builder のファイルだけを取り込み他の builder のファイルには触れないコミット、`check` が報告する
残り物とその宛先、`report` が書く報告(`build-notes.md` であって旧名ではない)、新しい名前が無いとき
だけ読む builder の旧名の報告、どのエージェントにどの名前を許すかを決めるゲート。

**差し戻されたファイルに 35 ケース**: 差し戻すファイルを持つエージェントの最終応答だけをそのまま保存し、
どんな不正な入力でも exit 0 で終わる hook。各ブロックを1バイトも変えずに書く `place`(非 ASCII、
行末の空白、コードフェンス、目印に似た行を含む本文)と、その journal への記録。何も書かずに拒否する
場合として、generator からの verdict、evaluator からの generator の報告、終わりの目印がないブロック、
同じファイルの二重、空、入れ子、どれか決められない複数の capture、ラウンドではないディレクトリ。
旧名 `report.md` より `build-notes.md` を優先する `notes-path`。

**エージェントに書かせるファイル名に 29 ケース**: `agents/`・`skills/`・`commands/`・`workflows/` に
出てくるすべての `.md` の名前を、プレースホルダを展開したうえで、Claude Code がサブエージェントの
`Write` に適用する規則と照らし合わせる。旧名 `report.md` に触れる箇所はすべて legacy と明記されて
いること、スクリプト間で名前が一致していること、拒否された書き込みを Bash で回り込めと指示する
プロンプトが残っていないことも確かめる。

**issue の記録とプロジェクトルールに 80 ケース**: 同じラウンドを2回記録しても記録が倍にならないこと、
2つのスプリントの同じ id を別の issue として扱うこと、2回目の final assessment が独立した範囲に
なること(そこでの同じ id は戻ってきた issue ではなく別の issue であり、記録し直したラウンドは元の
final assessment に留まる)、何をもって「戻ってきた」とするか、記録が何を
「解決済み」と呼んでよいか(issue を挙げなかったラウンドが前のラウンドの issue を解消すること、
non-blocking issue を修正済みと呼ばないこと、ラウンドの行がなかった頃の記録の読み方)、
次のスプリントに何を渡すか、引き受けた issue は名指しされた基準がすべて pass したときだけ閉じ、
再び fail すれば開き直ること、
トリガーのないルールや何にでも当たるトリガーの拒否、そして判定の処理。
`.harness/rules.json` に書かれたルール自身のキーワードが、追加した瞬間にそのルールを発火させない
ことも含む。

**plan に 97 ケース**: 最初の plan の前には記録がどこにも書かれないこと、新しい plan が
現在の plan が `done` のときにだけ始められること(未着手なら計画し直し、ビルド途中なら拒否)、
backlog・報告・issue の記録・コスト台帳が現在の plan のディレクトリに入り、番号が plan ごとに
振り直されること、完了した plan の記録を `--plan` で読めること、guard が現在の plan の中では
これまでと同じ規則を適用し、完了した plan と `plans.json` への書き込みをどのエージェントにも
許さないこと、`plans.json` が読めないときはどの plan にも書かせないこと、0.23.0 より前の run が
そのまま動き、`done` になってからだけ中身を変えずに `plans/01-…` へ移せること。

**backlog に 74 ケース**: 人間が追加した項目が、求めた時点で承認済みになること、その文面をファイルから
取り、引用符・バッククォート・`$(…)` も含めて書かれたとおりに記録すること、大文字小文字や空白だけを
変えた同じ依頼では何も追加されないこと、エージェントの提案が人間の判断を待ち、誰が、どの観点で、
どのスプリントまたは final のラウンドで挙げたかが刻まれること、提案ファイルが読めない、証拠がない、
自分で status を持ち込んでいる、誰も書かない名前が付いている、のいずれかならファイル全体を拒否し、
隣にある正常なファイルは記録すること、最後の判断が勝つこと、未知の id があれば呼び出し全体が
失敗すること、`pending` が渡すのは承認済みの項目だけで、未判断の提案は決して渡さないこと、
`specified` が、`spec.md` の名指ししていない項目を拒否すること(仕様にある `BL-20` は `BL-2` ではない)、
判断がすでに仕様に入った項目を取り消さないこと、壊れた記録の行を読み飛ばすこと。

**報告された不具合に 43 ケース**: 報告を、引用符・バッククォート・`$(…)` も含めて書かれたとおりに記録し、
そのとき run が何をしていたかを刻むこと、大文字小文字や空白だけを変えた同じ報告では何も追加されないこと、
空の報告や長すぎる報告を拒否すること、`hand` が open の報告をすべて書き出し、まだ残っている報告には
最後の evaluator が見たことを添えること(open のものがなければファイルを書かず、古いファイルは消す)、
`record` が verdict から各結果を、その証拠、ラウンド、記録された issue とともに取り込むこと、
同じ verdict を2回記録しても何も追加されないこと、もう一度渡されるのはまだ open のものだけで、
直ったものも人間に差し戻されたものも渡されないこと、最後の結果が勝つので、直ったあとで `present` と
判定された報告は open に戻ること、存在しない報告への結果があれば何も記録しないこと、resolved の報告は
取り下げられないこと、取り下げは後の verdict が何と言おうと覆らないこと、resolved または withdrawn に
なった欠陥をもう一度報告すると新しい報告になること、壊れた記録の行を読み飛ばすこと。

**issue ループに 109 ケース**: 偽の `gh` と偽の `claude` を相手にし、git のリポジトリ、worktree、プロセスは
本物を使う。開いた依存のない承認済み issue がすべて、それぞれ専用の worktree と専用のブランチで始まり、
メインのチェックアウトのブランチは変わらないこと、開いている issue、not planned で閉じられた issue、
別リポジトリの issue に blocked by とされた issue は始めず、依存先が completed になれば始めること、
セッションは最大5つ、または `maxParallel` までであること、パーミッションモードがなければ何も取り上げない
こと、いなくなったワーカーを最大3回まで起動し直し、そのあとはログの末尾を添えて issue を blocked に
すること、すでに存在するブランチやどこにも存在しないブランチは、上書きしてビルドせずに blocked に
すること、plan を始められない base では何も取り上げず worktree も残さないこと、base が動くと開いている
pull request に refresher が付き、動くたびに新しいジョブになること、マージされた pull request が issue を
閉じて依存していた issue を解放すること、閉じられた pull request がその issue だけを blocked にすること、
それぞれ plan を足した2つのブランチのマージで `plans.json` にすべての plan が残り、プロダクトのファイルの
衝突は拒否して worktree を元に戻すこと、issue が閉じられたら worktree を取り除くが、コミットされていない
作業の上では決して行わないこと、issue の文面が一字一句そのままアイデアのファイルに届くこと、
pull request を開くのは、完了していてその issue から始めた plan に対してだけで、draft であること、
承認ラベルを付けるコードがどこにもないこと。

**コスト台帳に 58 ケース**: 最後の1リクエストではなく全リクエストを合計すること、hook の開始後に
transcript へ届いた最後の応答も数えること、ストリームで複数行に
分かれた応答を1回だけ数えること、複数回停止したエージェントのスナップショットを加算せず置き換えること、
hook がどんな不正な入力でも exit 0 で終わり、読めない transcript をゼロではなく `null` として記録
すること、0.10.0 より前の `state.json` のエントリをトークン合計に入れないこと、経過時間の内訳では、
並行して動いたエージェントを1回だけ数え、短い空きをエージェントの合間の時間に、長い空きを中断として
分けること。

プロンプトではなくこれらのスクリプトをテストしているのは、これらが*気づかれないまま*壊れるからです
(最後の1つは例外的にプロンプトを検査しますが、それはプロンプトのこの性質が同じように気づかれないまま
壊れるからです)。

- エージェントに Claude Code が拒否するファイルを書かせると、拒否は run の途中で起き、ループが止まる。
- `place` が甘くなると、あるエージェントの言葉が別のエージェントのファイルに入り込む。

- contract の validator が拒否しなくなると、contract は再び上限を超えて膨らみ、run のすべての
  フェーズが遅く高くなる。
- guard が拒否しなくなっても、ハーネスは動き続け、すべての verdict が自作自演になる。
- verdict の validator が拒否しなくなると、何も測っていないラウンドが pass に見える。
- レビューの補助スクリプトが exit code で嘘をつくと、受けていないセカンドオピニオンや、別の diff に
  ついてのセカンドオピニオンをラウンドが記録してしまう。
- 台帳が記録をやめたり二重に数えたりしても、表はもっともらしく見え、「何を外すか」の判断がすべて
  その表に基づいて下される。
- テスト変更レポートが消されたテストに気づかなくなると、スイートは再び自分で自分を保証するようになる。
- 統合が甘くなると、主張より少ししか測っていないラウンドが pass に見える。
- ルールの判定がルールを発火させなくなると、そのルールが尋ねるはずだった問いを、evaluator は
  二度と尋ねられない。
- backlog が、`spec.md` の名指ししていない項目を「仕様に入った」と記録すると、人間が承認したものが
  二度と渡されず、実装もされない。
- 報告された不具合の記録が、どの evaluator も直ったと確認していない報告を resolved と呼んだり、
  まだ open の報告を渡さなくなったりすると、人間が報告した欠陥は取りこぼされ、それでも run は
  `done` で終わる。
- 分担表の validator が重なったパスを受け入れるようになっても、ビルドは完了する。ただし、ある
  builder の成果が別の builder の成果で置き換えられている。

どれも目に見える症状が出ません。一方、プロンプトが劣化すれば、その出力は誰かが読むので気づけます。
