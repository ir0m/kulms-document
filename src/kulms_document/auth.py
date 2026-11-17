"""ブラウザ (Playwright) を使った KULMS へのログインと Cookie の取得。

京大の SSO は多要素認証があるため、ID/パスワードはツール側で扱わず、
ブラウザ画面でユーザー自身にログインしてもらい、成功後の Cookie だけを保存する。
ブラウザプロファイルを永続化しているので、SSO 側のセッションが生きていれば
次回以降はヘッドレスで自動的にログインが完了する。
"""

from __future__ import annotations

import sys
from urllib.parse import urlparse

from .api import KulmsClient, SessionExpired, load_cookies, save_cookies
from .config import Config


def _logged_in_url(cfg: Config, url: str) -> bool:
    u = urlparse(url)
    return (
        u.hostname == urlparse(cfg.domain).hostname
        and u.path.startswith(cfg.portal_path)
        and "login" not in u.path
    )


def browser_login(cfg: Config, headless: bool, timeout_sec: float) -> list[dict]:
    """ブラウザでログインし、KULMS ドメインの Cookie を返す。失敗時は SessionExpired。"""
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeout
        from playwright.sync_api import sync_playwright
    except ImportError as e:  # pragma: no cover
        raise SystemExit("playwright がインストールされていません: uv sync を実行してください") from e

    cfg.profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        launch_kwargs: dict = {"headless": headless}
        if cfg.browser_channel:
            launch_kwargs["channel"] = cfg.browser_channel
        try:
            ctx = p.chromium.launch_persistent_context(str(cfg.profile_dir), **launch_kwargs)
        except PlaywrightError as e:
            raise SystemExit(
                "ブラウザを起動できませんでした。`uv run playwright install chromium` を実行するか、"
                f"config.json の browser_channel を \"chrome\" にしてください。\n{e}"
            ) from e
        try:
            # ロードバランサの Cookie が残っているとログインに失敗することがある（参考実装と同じ対処）
            ctx.clear_cookies(name="AWSALB")
            ctx.clear_cookies(name="AWSALBCORS")
        except (PlaywrightError, TypeError):
            pass
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(cfg.domain + cfg.login_path)
            if not headless and cfg.user_id:
                try:
                    page.fill('input[name="username"]', cfg.user_id, timeout=5000)
                    page.click('input[name="password"]', timeout=2000)
                except PlaywrightTimeout:
                    pass
            page.wait_for_url(lambda url: _logged_in_url(cfg, url), timeout=timeout_sec * 1000)
            page.wait_for_load_state("domcontentloaded")
            return ctx.cookies(cfg.domain)
        except PlaywrightTimeout as e:
            raise SessionExpired("ログインがタイムアウトしました") from e
        except PlaywrightError as e:
            # ユーザーがブラウザを閉じた場合など
            raise SessionExpired(f"ログインが中断されました: {e}") from e
        finally:
            try:
                ctx.close()
            except PlaywrightError:
                pass


def login(cfg: Config, interactive: bool = True, timeout_sec: float = 600) -> KulmsClient:
    """保存済み Cookie → ヘッドレス自動ログイン → 対話ログイン の順に試す。"""
    client = KulmsClient(cfg.domain, load_cookies(cfg.cookies_path), cfg.login_path)
    if client.is_logged_in():
        return client

    attempts = [(True, 30.0)]
    if interactive:
        attempts.append((False, timeout_sec))
    for headless, t in attempts:
        if not headless:
            print("ブラウザで KULMS にログインしてください...", file=sys.stderr)
        try:
            cookies = browser_login(cfg, headless=headless, timeout_sec=t)
        except SessionExpired:
            continue
        client = KulmsClient(cfg.domain, cookies, cfg.login_path)
        if client.is_logged_in():
            save_cookies(cfg.cookies_path, cookies)
            return client
    raise SessionExpired(
        "ログインできませんでした。`kulms login` を実行してブラウザでログインしてください。"
    )
