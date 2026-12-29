# KULMS (`kulms-document`)

KULMS（京都大学 学習支援サービス / Sakai）の「授業資料（リソース）」をローカルへ保存・差分同期するコマンドラインツールと、パスキー環境向けブラウザ拡張機能です。[lambda-haru/KULMS.Local](https://github.com/lambda-haru/KULMS.Local) の仕組みを参考に Python で実装しています。

## 画面

| パスキーログイン送信 ブラウザ拡張機能（ライト / ダーク・墨テーマ） |
|---|
| <img src="docs/images/popup.png" width="600" alt="KULMS ログイン送信 拡張機能ポップアップ（ライト・ダーク）"> |

## クイックスタート

Python 3.12 以降と [uv](https://docs.astral.sh/uv/) が必要です。

**1. 入れる**

```sh
git clone https://github.com/ir0m/kulms-document.git ~/dev/core/kulms-document
cd ~/dev/core/kulms-document
uv sync
uv run playwright install chromium   # システムの Chrome を使う場合は不要
```

**2. 設定を初期化する（任意）**

```sh
uv run kulms config --init
```

`~/.config/kulms-document/config.json` が作成されます（無くても既定値 `~/授業資料` で動作します）。

**3. ログインして同期する**

```sh
uv run kulms login
uv run kulms sync
```

## 主な機能

- **SSO ログイン＆Cookie 永続化**: Playwright でユーザー自身が SSO（MFA 含む）ログインし、ID/パスワードは保存せず Cookie のみ `~/.config/kulms-document/cookies.json`（権限 `600`）へ保存。ブラウザプロファイル維持により次回以降はヘッドレスで自動ログインします。
- **安全な差分同期**:
  - 未取得ファイルのみダウンロード、未更新はスキップ、KULMS 側で削除されたファイルはローカルに保持。
  - ローカル編集済みファイル（書き込み済み PDF 等）が KULMS 側で更新された場合は `名前.local-日時.pdf` へ退避してから上書き。
  - URL リンク（`text/url`）は開くと遷移する `.html` として保存。
- **Study（`study-hub`）との連携**: `~/授業資料/.kulms/sites.json` を通じて **Study** の「授業資料」タブへ開講期・時間割順で自動表示。`kulms login --remote` でスマホやヘッドレス環境からもログインできます。
- **パスキー環境向けブラウザ拡張機能（`extension/`）**: Chrome / Edge / Firefox 共通の墨（完全白黒・ライト/ダーク対応）拡張機能で、手元のブラウザの KULMS セッションを **Study** へ安全に送信します（`lms.gakusei.kyoto-u.ac.jp` の Cookie のみ読み取り、受信側でログイン有効性を検証、`addons-linter` 警告 0 件）。

## コマンド・設定

### コマンド一覧

| 用途 | コマンド |
|---|---|
| ブラウザでログイン（初回・セッション切れ時） | `uv run kulms login` |
| サーバー経由のリモートログイン（Study から呼び出し） | `uv run kulms login --remote` |
| 保存済みログインの有効確認 | `uv run kulms status` |
| Cookie の取り込み（拡張機能から使用） | `uv run kulms import-cookies < cookies.json` |
| 受講サイト一覧表示 | `uv run kulms sites` |
| 全サイトの資料を同期 | `uv run kulms sync` |
| サイト名／ID で絞り込んで同期・dry-run・保存先指定 | `uv run kulms sync -s 線形代数 [-n] [-d ./out]` |
| cron 等の非対話同期（要ログイン時は終了コード `2`） | `uv run kulms sync --no-interactive` |
| 設定ファイル初期化 | `uv run kulms config --init` |
| ブラウザ拡張機能 zip 生成（Chrome / Edge / Firefox 共通） | `uv run kulms extension-zip -o dist/kulms-login-extension.zip` |

> 終了コード: `0` 成功 / `1` 一部失敗 / `2` 要ログイン

### 環境変数・設定

設定ディレクトリは環境変数 `KULMS_CONFIG_DIR`（既定 `~/.config/kulms-document`）で変更できます。

| 設定キー（`config.json`） | 既定値 | 説明 |
|---|---|---|
| `output_dir` | `~/授業資料` | 授業資料の保存先（Study もこの値を参照） |
| `exclude_sites` | `[]` | 同期しないサイト（ID またはタイトル部分一致） |
| `user_id` | `""` | ログイン画面へ自動入力する ECS-ID / SPS-ID |
| `browser_channel` | `""` | `"chrome"` 指定でシステムの Google Chrome を使用 |
| `domain` | `https://lms.gakusei.kyoto-u.ac.jp` | KULMS の URL |

### 構成

| パス | 役割 |
|---|---|
| `kulms/` | CLI 本体（ログイン・Sakai `/direct` API 取得・差分同期・拡張機能 zip 生成） |
| `extension/` | パスキーログイン送信 ブラウザ拡張機能（`manifest.json`・`popup.html`・`popup.js`） |
| `dist/kulms-login-extension.zip` | 配布用ビルド成果物（Chrome / Edge 用 `.zip`、Study からは同内容を Firefox 用 `.xpi` でも配布） |
| `~/授業資料/.kulms/` | `manifest.json`（同期状態）・`sites.json`（サイト名と開講期情報） |

## 運用・テスト

- **定期同期（cron 例）**:

```cron
0 * * * * cd ~/dev/core/kulms-document && uv run kulms sync --no-interactive >> ~/kulms-sync.log 2>&1
```

- **ブラウザ拡張機能の導入**:
  - **Chrome / Edge**: `dist/kulms-login-extension.zip` を展開し、拡張機能管理のデベロッパーモードから「パッケージ化されていない拡張機能を読み込む」で選択します。
  - **Firefox（140 以降）**: Study の「パスキーでログインする場合」から `.xpi` を展開せずに読み込みます（`about:debugging` →「一時的なアドオンを読み込む」、常駐は addons.mozilla.org の unlisted 署名または Developer Edition で `xpinstall.signatures.required=false`）。ブラウザで KULMS からログアウトすると共有セッションも失効するため再送信してください。
- **テスト**:

```sh
uv run pytest
```

> **注意**: 授業資料の著作権は各教員等に帰属します。個人の学習目的の範囲で利用し、再配布しないでください。`cookies.json` はログインセッションそのもののため他人と共有しないでください。
