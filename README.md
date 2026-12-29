# kulms-document

KULMS（京都大学 学習支援サービス / Sakai）の「授業資料（リソース）」をローカルに保存・差分同期するコマンドラインツールです。
[lambda-haru/KULMS.Local](https://github.com/lambda-haru/KULMS.Local) の仕組み（ブラウザでSSOログイン → Cookie を使って Sakai の `/direct` API から資料を取得）を参考に、Python で CLI として実装しています。

## 仕組み

1. **ログイン** — Playwright でブラウザを開き、ユーザー自身が SSO（多要素認証を含む）でログインします。ツールは ID/パスワードを扱わず、ログイン後の Cookie だけを `~/.config/kulms-document/cookies.json`（権限 600）に保存します。
   ブラウザのプロファイルも保存するので、SSO のセッションが残っていれば次回以降はヘッドレスで自動ログインします。
2. **サイト一覧** — `GET /direct/site.xml?_limit=50&_start=N` を順に取得。
3. **資料一覧** — `GET /direct/content/site/{siteId}.xml` を取得し、フォルダ/ファイル名は表示タイトルを使ってローカルのパスに対応させます。
4. **ダウンロード** — `/access/content/group/...` から取得し、ファイルの更新日時を KULMS 側の更新日時に合わせます。
   リンク（`text/url`）は、開くとリンク先に飛ぶ `.html` として保存します。

保存先の構成:

```
~/授業資料/
├── .kulms/manifest.json        # 同期状態（消すと次回は更新日時で再判定）
├── .kulms/sites.json           # サイトID・サイト名・フォルダ名の対応（閲覧アプリが授業名・開講期の判定に使う）
├── [2026前期月1]線形代数学A/
│   ├── 講義資料/
│   │   └── 第1回.pdf
│   └── 参考サイト.html
└── ...
```

### 同期のルール

| 状況 | 動作 |
| --- | --- |
| ローカルに無い | ダウンロード |
| KULMS 側が更新されていない | スキップ |
| KULMS 側が更新され、ローカルは未編集 | 上書き |
| KULMS 側が更新され、ローカルで編集済み（PDF に書き込んだ等） | 編集版を `名前.local-日時.pdf` に退避してから上書き |
| KULMS 側で削除された | ローカルには残す |

## セットアップ

[uv](https://docs.astral.sh/uv/) を使います。

```bash
uv sync
uv run playwright install chromium   # ログイン用ブラウザ（システムの Chrome を使う場合は不要。下記設定参照）
```

## 使い方

```bash
uv run kulms login            # ブラウザが開くのでログイン（初回のみ／セッション切れ時）
uv run kulms status           # 保存済みのログインが有効か（{"logged_in": true/false}）
uv run kulms import-cookies < cookies.json   # ブラウザの KULMS の Cookie を取り込む（通常は拡張機能が使う）
uv run kulms sites            # 受講サイト一覧（ID とタイトル）
uv run kulms sync             # 全サイトの資料を ~/授業資料 に同期
uv run kulms sync -s 線形代数  # タイトル部分一致 or サイトID で絞り込み（複数指定可）
uv run kulms sync -n          # dry-run: 何がダウンロードされるかだけ表示
uv run kulms sync -d ./out    # 保存先を指定
```

`sync` / `sites` はセッションが切れていると自動で再ログインを試み、必要ならブラウザを開きます。
cron などで定期実行する場合は `--no-interactive` を付けると、ブラウザを開かず終了コード 2 で終わります。

```cron
0 * * * * cd /path/to/kulms-document && uv run kulms sync --no-interactive >> ~/kulms-sync.log 2>&1
```

終了コード: `0` 成功 / `1` 一部失敗 / `2` 要ログイン

## 設定

`uv run kulms config --init` で `~/.config/kulms-document/config.json` が作成されます（無くても既定値で動きます）。

| キー | 既定値 | 説明 |
| --- | --- | --- |
| `output_dir` | `~/授業資料` | 保存先 |
| `exclude_sites` | `[]` | 同期しないサイト（ID またはタイトルの部分一致） |
| `user_id` | `""` | ログイン画面に自動入力する ECS-ID / SPS-ID |
| `browser_channel` | `""` | `"chrome"` でシステムの Google Chrome を使う |
| `domain` | `https://lms.gakusei.kyoto-u.ac.jp` | KULMS の URL |

設定ディレクトリは環境変数 `KULMS_CONFIG_DIR` で変更できます。

## 学習管理アプリでの閲覧

`~/dev/core/study-hub` の閲覧アプリ（http://localhost:4173）の「授業資料」で、保存した資料を
開講期 → 時間割順の授業 → KULMS のフォルダの階層で開けます。
**ログインもこの画面から行えます**（「授業資料」の上の「ログイン」）。アプリが `kulms login --remote` を起動し、サーバー側のヘッドレスブラウザに表示された KU 認証の入力欄（ID・パスワード・ワンタイムパスワードなど）をフォームとして中継します。画面を持たないサーバーでも、スマートフォンからログインできます。アプリは `output_dir` をこの設定ファイルから読むので、保存先を変えても追加の設定は不要です。同期後はページを再読込すると反映されます。

## 開発

```bash
uv run pytest
```

## 注意

- 授業資料の著作権は各教員等に帰属します。保存した資料は個人の学習目的の範囲で利用し、再配布しないでください。
- `cookies.json` はログインセッションそのものです。他人と共有しないでください。

## パスキーでのログイン（ブラウザ拡張機能）

パスキーは、ログインしているブラウザと手元の端末（指紋・Face ID など）の間で行う認証です。そのため `kulms login --remote`（サーバー側のブラウザ）では使えません。
代わりに、普段のブラウザで KULMS にログインし、そのセッションを拡張機能「KULMS ログイン送信」（`extension/`）で学習管理アプリに送ります。

1. 拡張機能を読み込む
   - 配布物は `uv run kulms extension-zip -o dist/kulms-login-extension.zip` で作る。`manifest.json` を zip の最上位に置いた 1 種類で、Chrome・Edge・Firefox 共通。学習管理アプリの「パスキーでログインする場合」から `.zip`（Chrome・Edge 用）と、同じ中身の `.xpi`（Firefox 用）をダウンロードできる
   - Chrome・Edge：zip を展開し、拡張機能の管理画面でデベロッパーモードを有効にして「パッケージ化されていない拡張機能を読み込む」で展開したフォルダ（または `extension/`）を選ぶ
   - Firefox（140 以降）：`.xpi` を展開せずに使う。about:debugging の「この Firefox」→「一時的なアドオンを読み込む」で選ぶか、addons.mozilla.org に署名用として提出する。フォルダを圧縮し直すと `manifest.json` が最上位から外れ、「manifest.json was not found」になる（Mac の Safari が zip を自動展開するため、Firefox 用は `.xpi` で配る）
2. そのブラウザで KULMS にパスキーでログインする
3. 拡張機能のボタン → 学習管理アプリの URL を確認 →「ログインを学習管理に送る」

拡張機能が読むのは `lms.gakusei.kyoto-u.ac.jp` の Cookie だけで、送り先は指定したアプリだけです。受け取った側では `kulms import-cookies` が KULMS のドメインの Cookie だけを残し、実際にログインできるか確かめてから保存します。
Firefox の「一時的なアドオン」はブラウザを再起動すると外れます。通常版の Firefox に常に入れておくには、Mozilla の署名が必要です（addons.mozilla.org の開発者アカウントで、一般公開しない「unlisted」として `web-ext sign` で署名する）。Firefox Developer Edition・Nightly なら、about:config で `xpinstall.signatures.required` を false にすると署名なしで入れられます。
この zip は addons.mozilla.org と同じ検査ツール（addons-linter）で、エラー・警告とも 0 件です。

送ったセッションはブラウザと共有されるので、ブラウザで KULMS からログアウトすると同期もできなくなります。その場合はもう一度送ってください。
