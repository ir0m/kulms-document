"""コマンドラインインターフェース: ``kulms login | import-cookies | status | sites | sync | config | extension-zip``"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .api import KulmsClient, SessionExpired, Site, import_browser_cookies, load_cookies, save_cookies
from .auth import browser_login, login
from .config import Config, config_dir
from .sync import Manifest, Stats, save_site_index, sync_site


def _match(site: Site, patterns: list[str]) -> bool:
    return any(p == site.id or p.lower() in site.title.lower() for p in patterns)


def cmd_login(cfg: Config, args: argparse.Namespace) -> int:
    if args.remote:
        from .remote import run_remote

        return run_remote(cfg, timeout_sec=args.timeout)
    cookies = browser_login(cfg, headless=False, timeout_sec=args.timeout)
    if not KulmsClient(cfg.domain, cookies, cfg.login_path).is_logged_in():
        print("ログインを確認できませんでした。", file=sys.stderr)
        return 1
    save_cookies(cfg.cookies_path, cookies)
    print(f"ログインしました。Cookie を保存しました: {cfg.cookies_path}")
    return 0


def cmd_import_cookies(cfg: Config, args: argparse.Namespace) -> int:
    """標準入力の JSON（ブラウザ拡張機能が読んだ KULMS の Cookie）でログインを取り込む。

    パスキーなど、サーバー側のブラウザでは通らない認証でも、普段のブラウザでログインした
    セッションをそのまま使える。有効なときだけ保存し、結果を JSON で出力する。
    """
    try:
        cookies = import_browser_cookies(json.loads(sys.stdin.read() or "null"), cfg.domain)
    except ValueError as e:
        print(json.dumps({"logged_in": False, "error": str(e)}, ensure_ascii=False))
        return 1
    if not KulmsClient(cfg.domain, cookies, cfg.login_path).is_logged_in():
        print(json.dumps({"logged_in": False, "error": "このブラウザの KULMS はログインしていません"}, ensure_ascii=False))
        return 2
    save_cookies(cfg.cookies_path, cookies)
    print(json.dumps({"logged_in": True}))
    return 0


def cmd_extension_zip(cfg: Config, args: argparse.Namespace) -> int:
    """ブラウザ拡張機能（extension/）を zip にする。

    既定は展開して Chrome・Edge に読み込む用（フォルダごと格納）。``--firefox`` は Firefox 用で、
    manifest.json を zip の最上位に置く（about:debugging でそのまま読み込め、AMO の署名にも出せる形）。
    ``-o`` が無ければ標準出力に書く。
    """
    import io
    import zipfile

    src = Path(__file__).resolve().parents[2] / "extension"
    if not src.is_dir():
        print(f"拡張機能が見つかりません: {src}", file=sys.stderr)
        return 1
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file():
                rel = f.relative_to(src)
                z.write(f, (rel if args.firefox else Path("kulms-login-extension") / rel).as_posix())
    if args.output:
        out = Path(args.output).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(buf.getvalue())
        print(f"作成しました: {out}", file=sys.stderr)
    else:
        sys.stdout.buffer.write(buf.getvalue())
    return 0


def cmd_status(cfg: Config, args: argparse.Namespace) -> int:
    """保存済み Cookie でログインできているかを JSON で表示する（ブラウザは開かない）。"""
    ok = KulmsClient(cfg.domain, load_cookies(cfg.cookies_path), cfg.login_path).is_logged_in()
    print(json.dumps({"logged_in": ok}))
    return 0 if ok else 2


def cmd_sites(cfg: Config, args: argparse.Namespace) -> int:
    client = login(cfg, interactive=not args.no_interactive)
    for s in client.sites():
        mark = " (除外)" if _match(s, cfg.exclude_sites) else ""
        print(f"{s.id}\t{s.title}{mark}")
    return 0


def cmd_sync(cfg: Config, args: argparse.Namespace) -> int:
    root = Path(args.dest).expanduser() if args.dest else cfg.output_path
    client = login(cfg, interactive=not args.no_interactive)

    sites = client.sites()
    if args.site:
        sites = [s for s in sites if _match(s, args.site)]
    else:
        sites = [s for s in sites if not _match(s, cfg.exclude_sites)]
    if not sites:
        print("同期対象のサイトがありません。", file=sys.stderr)
        return 1

    manifest = Manifest(root)
    total = Stats()
    print(f"保存先: {root}" + ("  [dry-run]" if args.dry_run else ""))
    if not args.dry_run:
        save_site_index(root, sites)
    for site in sites:
        print(f"[{site.title}]")
        try:
            st = sync_site(client, site, root, manifest, dry_run=args.dry_run)
        except SessionExpired:
            raise
        except Exception as e:
            print(f"  ! サイトの取得に失敗しました: {e}", file=sys.stderr)
            total.failed.append((site.title, str(e)))
            continue
        finally:
            if not args.dry_run:
                manifest.save()
        total.downloaded += st.downloaded
        total.updated += st.updated
        total.skipped += st.skipped
        total.failed += st.failed

    print(
        f"\n新規 {len(total.downloaded)} / 更新 {len(total.updated)} / "
        f"変更なし {total.skipped} / 失敗 {len(total.failed)}"
    )
    return 1 if total.failed else 0


def cmd_config(cfg: Config, args: argparse.Namespace) -> int:
    if args.init:
        path = cfg.save()
        print(f"設定ファイルを作成しました: {path}")
    else:
        print(f"# {config_dir() / 'config.json'}")
        print(json.dumps(asdict(cfg), ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kulms", description="KULMS の授業資料をローカルに保存します")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("login", help="ブラウザを開いて KULMS にログインし、Cookie を保存する")
    sp.add_argument("--timeout", type=float, default=600, help="ログイン待ちの秒数 (既定: 600)")
    sp.add_argument(
        "--remote",
        action="store_true",
        help="ヘッドレスブラウザを標準入出力の JSON で操作する（学習管理アプリの Web UI 用）",
    )
    sp.set_defaults(func=cmd_login)

    sp = sub.add_parser(
        "import-cookies", help="ブラウザ拡張機能が読んだ KULMS の Cookie（標準入力の JSON）でログインを取り込む"
    )
    sp.set_defaults(func=cmd_import_cookies)

    sp = sub.add_parser("extension-zip", help="ブラウザ拡張機能を zip にする（既定は標準出力）")
    sp.add_argument("--firefox", action="store_true", help="Firefox 用（manifest.json を zip の最上位に置く）")
    sp.add_argument("-o", "--output", help="書き出す zip のパス")
    sp.set_defaults(func=cmd_extension_zip)

    sp = sub.add_parser("status", help="保存済みのログインが有効か確認する（JSON を出力）")
    sp.set_defaults(func=cmd_status)

    for name, func, help_ in [
        ("sites", cmd_sites, "受講しているサイト（授業）の一覧を表示する"),
        ("sync", cmd_sync, "授業資料をダウンロード・差分同期する"),
    ]:
        sp = sub.add_parser(name, help=help_)
        sp.add_argument(
            "--no-interactive",
            action="store_true",
            help="ログインが必要でもブラウザ画面を開かずに失敗する（cron 向け）",
        )
        sp.set_defaults(func=func)
        if name == "sync":
            sp.add_argument(
                "-s", "--site", action="append",
                help="対象サイト（ID またはタイトルの部分一致）。複数指定可。省略時は全サイト",
            )
            sp.add_argument("-d", "--dest", help="保存先ディレクトリ（設定の output_dir を上書き）")
            sp.add_argument("-n", "--dry-run", action="store_true", help="ダウンロードせず予定だけ表示")

    sp = sub.add_parser("config", help="設定を表示する")
    sp.add_argument("--init", action="store_true", help="既定値で設定ファイルを作成する")
    sp.set_defaults(func=cmd_config)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = Config.load()
    try:
        return args.func(cfg, args)
    except SessionExpired as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
