# KULMS (`kulms-document`)

KULMS（京都大学 学習支援サービス / Sakai）の「授業資料（リソース）」をローカルへ保存・差分同期するコマンドラインツールと、パスキー環境向けブラウザ拡張機能です。
[lambda-haru/KULMS.Local](https://github.com/lambda-haru/KULMS.Local) の仕組み（ブラウザで SSO ログイン → Cookie で Sakai の `/direct` API から資料取得）を参考に Python で実装しています。

## 仕組み

1. **ログイン**: Playwright でブラウザを開き、ユーザー自身が SSO（多要素認証を含む）でログインします。ツールは ID/パスワードを保存せず、ログイン後の Cookie のみを `~/.config/kulms-document/cookies.json`（権限 `600`）に保存します。ブラウザプロファイルも保持するため、SSO セッションが残っていれば次回以降はヘッドレスで自動ログインします。
2. **サイト一覧**: `GET /direct/site.xml?_limit=50&_start=N` を順に取得します。
3. **資料一覧**: `GET /direct/content/site/{siteId}.xml` を取得し、表示タイトルからローカルのフォルダ／ファイルパスへ対応させます。
4. **ダウンロード**: `/access/content/group/...` から取得し、更新日時を KULMS 側へ合わせます。URL リンク（`text/url`）は開くと遷移する `.html` として保存します。

保存先の構成:

```text
~/授業資料/
├── .kulms/manifest.json        # 同期状態（消すと次回は更新日時で再判定）
├── .kulms/sites.json           # サイト ID・名前・フォルダ名の対応（Study が開講期・時間割順の判定に使用）
├── [2026前期月1]線形代数学A/
│   ├── 講義資料/
│   │   └── 第1回.pdf
│   └── 参考サイト.html
└── ...
```

### 同期ルール

| 状況 | 動作 |
|---|---|
| ローカルに無い | ダウンロード |
| KULMS 側が更新されていない | スキップ |
| KULMS 側が更新され、ローカルは未編集 | 上書き |
| KULMS 側が更新され、ローカルで編集済み（PDF への書き込み等） | 編集版を `名前.local-日時.pdf` へ退避してから上書き |
| KULMS 側で削除された | ローカルには残す |

## セットアップ

[uv](https://docs.astral.sh/uv/) を使います。

```bash
uv sync
uv run playwright install chromium   # ログイン用ブラウザ（システムの Chrome を使う場合は不要）
```

## 使い方

```bash
uv run kulms login                           # ブラウザでログイン（初回・セッション切れ時）
uv run kulms status                          # 保存済みログインの有効確認（{"logged_in": true/false}）
uv run kulms import-cookies < cookies.json   # ブラウザの KULMS Cookie を取り込む（拡張機能から使用）
uv run kulms sites                           # 受講サイト一覧（ID・タイトル）
uv run kulms sync                            # 全サイトの資料を ~/授業資料 へ同期
uv run kulms sync -s 線形代数                # タイトル部分一致またはサイト ID で絞り込み（複数可）
uv run kulms sync -n                         # dry-run（ダウンロード対象のみ表示）
uv run kulms sync -d ./out                   # 保存先を指定
```

`sync` / `sites` はセッション切れ時に自動再ログインを試みます。cron 等での定期実行時は `--no-interactive` を付けるとブラウザを開かず終了コード `2` で終了します。

```cron
0 * * * * cd /path/to/kulms-document && uv run kulms sync --no-interactive >> ~/kulms-sync.log 2>&1
```

終了コード: `0` 成功 / `1` 一部失敗 / `2` 要ログイン

## 設定

`uv run kulms config --init` で `~/.config/kulms-document/config.json` を作成します（無くても既定値で動作します）。設定ディレクトリは環境変数 `KULMS_CONFIG_DIR` で変更できます。

| キー | 既定値 | 説明 |
|---|---|---|
| `output_dir` | `~/授業資料` | 保存先 |
| `exclude_sites` | `[]` | 同期しないサイト（ID またはタイトルの部分一致） |
| `user_id` | `""` | ログイン画面へ自動入力する ECS-ID / SPS-ID |
| `browser_channel` | `""` | `"chrome"` を指定するとシステムの Google Chrome を使用 |
| `domain` | `https://lms.gakusei.kyoto-u.ac.jp` | KULMS の URL |

## Study（学習管理アプリ）との連携

`~/dev/core/study-hub` の **Study**（`http://localhost:4173`）の「授業資料」タブから、保存した資料を開講期 → 時間割順の授業 → フォルダ階層で閲覧できます。

- **リモートログイン**: 「授業資料」上部の「ログイン」から `kulms login --remote` を起動し、ヘッドレス環境やスマートフォンからも KU 認証フォームを中継してログインできます。
- Study は `~/.config/kulms-document/config.json` の `output_dir` を読むため、保存先を変更しても追加設定は不要です。

## パスキーログイン用ブラウザ拡張機能

パスキーは端末ローカルのブラウザと生体認証の間で完結するため、`kulms login --remote`（サーバー側ブラウザ）では利用できません。普段のブラウザで KULMS へパスキーログインし、拡張機能「KULMS ログイン送信」（`extension/`、墨・完全白黒のライト/ダーク対応 UI）でセッションを Study へ送信します。

1. **配布物の生成・読み込み**:
   - `uv run kulms extension-zip -o dist/kulms-login-extension.zip` で Chrome / Edge / Firefox 共通のパッケージ（`manifest.json` 最上位配置）を作成します。Study の「パスキーでログインする場合」から `.zip`（Chrome・Edge 用）および同内容の `.xpi`（Firefox 用）をダウンロードできます。
   - **Chrome / Edge**: zip を展開し、拡張機能管理画面でデベロッパーモードを有効にして「パッケージ化されていない拡張機能を読み込む」で展開フォルダ（または `extension/`）を選択します。
   - **Firefox（140 以降）**: `.xpi` を展開せずに `about:debugging` →「一時的なアドオンを読み込む」で読み込むか、addons.mozilla.org へ unlisted 署名して利用します（通常版 Firefox の一時アドオンは再起動で解除されます。Developer Edition / Nightly では `xpinstall.signatures.required=false` で常駐可能）。`addons-linter` エラー・警告 0 件を確認済みです。
2. ブラウザで KULMS にパスキーでログインします。
3. 拡張機能ポップアップを開き、Study の URL を確認して「ログインを学習管理に送る」を押します。

拡張機能が参照するのは `lms.gakusei.kyoto-u.ac.jp` の Cookie のみで、受信側の `kulms import-cookies` でも KULMS ドメインの Cookie だけを残してログイン有効性を検証します。ブラウザ側で KULMS からログアウトすると共有セッションも失効するため、その場合は再送信してください。

## 開発・テスト

```bash
uv run pytest
```

## 注意

- 授業資料の著作権は各教員等に帰属します。個人の学習目的の範囲で利用し、再配布しないでください。
- `cookies.json` はログインセッションそのものです。他人と共有しないでください。
