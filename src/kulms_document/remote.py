"""Web UI から操作するリモートログイン (``kulms login --remote``)。

サーバー側でヘッドレスブラウザを動かし、標準入出力の JSON 行で操作する。
特定のログイン画面の作りに依存しないよう、表示中の入力欄・ボタンを汎用的に抜き出して返し、
Web UI はそれをフォームとして再現する（ワンタイムパスワードなどの多要素認証もそのまま扱える）。

出力（1 行 1 JSON）:
  {"event": "page", "rev": n, "url", "title", "fields": [...], "screenshot": "data:image/jpeg;base64,...", "viewport": {...}}
  {"event": "notice", "message"}    操作に失敗したときなど
  {"event": "done"}                 ログイン完了（Cookie 保存済み）
  {"event": "error", "message"}     終了

入力（1 行 1 JSON）:
  {"cmd": "submit", "rev": n, "values": {fieldId: 値}, "click": fieldId | null}
  {"cmd": "click_at", "rev": n, "x": 数値, "y": 数値}   スクリーンショット上の座標
  {"cmd": "cancel"}

パスワードなどの入力値はブラウザに入力するだけで、ログにも出力にも残さない。
"""

from __future__ import annotations

import base64
import json
import queue
import sys
import threading
import time

from .api import KulmsClient, save_cookies
from .auth import _logged_in_url
from .config import Config

VIEWPORT = {"width": 900, "height": 900}

# パスキー（WebAuthn）はサーバー側のブラウザでは使えない（認証器は利用者の手元にある）。
# 要求されたことを記録し、Web UI でブラウザ拡張機能を使うよう案内する。
# 入力欄の自動補完としての要求（mediation: "conditional"）は数えない。
WEBAUTHN_WATCH_JS = r"""
(() => {
  const c = navigator.credentials;
  if (!c) return;
  for (const name of ['get', 'create']) {
    const orig = c[name] && c[name].bind(c);
    if (!orig) continue;
    c[name] = (opts) => {
      if (opts && opts.publicKey && opts.mediation !== 'conditional') {
        try { sessionStorage.setItem('__kulmsPasskey', '1'); } catch (e) {}
        window.__kulmsPasskey = true;
      }
      return orig(opts);
    };
  }
})();
"""
PASSKEY_JS = "() => { try { return !!window.__kulmsPasskey || sessionStorage.getItem('__kulmsPasskey') === '1'; } catch (e) { return !!window.__kulmsPasskey; } }"
IDLE_CHECK_SEC = 2.0

# 表示中の入力欄・ボタンに data-kulms-field="f0, f1, ..." を振り、種類とラベルを返す
EXTRACT_JS = r"""
() => {
  const text = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = e => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const labelOf = e => {
    if (e.labels && e.labels.length) return text(e.labels[0].innerText);
    if (e.getAttribute('aria-label')) return text(e.getAttribute('aria-label'));
    if (e.placeholder) return text(e.placeholder);
    let p = e.parentElement;
    for (let i = 0; i < 3 && p; i++, p = p.parentElement) {
      const t = text(p.innerText);
      if (t) return t.slice(0, 80);
    }
    return e.name || e.id || '';
  };
  document.querySelectorAll('[data-kulms-field]').forEach(e => e.removeAttribute('data-kulms-field'));
  const fields = [];
  for (const e of document.querySelectorAll('input, select, textarea, button, [role=button]')) {
    if (!visible(e) || e.disabled) continue;
    const tag = e.tagName.toLowerCase(), type = (e.getAttribute('type') || '').toLowerCase();
    let kind;
    if (tag === 'button' || type === 'submit' || type === 'button' || e.getAttribute('role') === 'button') kind = 'button';
    else if (['hidden', 'file', 'image', 'reset'].includes(type)) continue;
    else if (type === 'checkbox' || type === 'radio') kind = type;
    else if (type === 'password') kind = 'password';
    else if (tag === 'select') kind = 'select';
    else kind = 'text';
    const id = 'f' + fields.length;
    e.setAttribute('data-kulms-field', id);
    const f = { id, kind, label: kind === 'button' ? text(e.innerText || e.value) : labelOf(e) };
    if (kind === 'checkbox' || kind === 'radio') f.checked = e.checked;
    if (kind === 'select') { f.options = [...e.options].map(o => ({ value: o.value, label: text(o.text) })); f.value = e.value; }
    if (kind === 'text') {
      f.value = e.value;
      f.numeric = e.inputMode === 'numeric' || e.autocomplete === 'one-time-code' || /otp|code|token/i.test(e.name + e.id);
    }
    fields.push(f);
  }
  return fields;
}
"""


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _read_commands(q: "queue.Queue[dict]") -> None:
    for line in sys.stdin:
        try:
            q.put(json.loads(line))
        except ValueError:
            continue
    q.put({"cmd": "cancel"})  # 親プロセスが終了した


def run_remote(cfg: Config, timeout_sec: float = 600) -> int:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    cmds: "queue.Queue[dict]" = queue.Queue()
    threading.Thread(target=_read_commands, args=(cmds,), daemon=True).start()

    cfg.profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        kwargs: dict = {"headless": True, "viewport": VIEWPORT, "locale": "ja-JP"}
        if cfg.browser_channel:
            kwargs["channel"] = cfg.browser_channel
        try:
            ctx = p.chromium.launch_persistent_context(str(cfg.profile_dir), **kwargs)
        except PlaywrightError as e:
            _emit({"event": "error", "message": f"ブラウザを起動できませんでした: {str(e).splitlines()[0]}"})
            return 1
        try:
            return _session(cfg, ctx, cmds, timeout_sec, PlaywrightError)
        finally:
            try:
                ctx.close()
            except PlaywrightError:
                pass


def _session(cfg: Config, ctx, cmds: "queue.Queue[dict]", timeout_sec: float, PlaywrightError) -> int:
    for name in ("AWSALB", "AWSALBCORS"):
        try:
            ctx.clear_cookies(name=name)
        except (PlaywrightError, TypeError):
            pass
    ctx.add_init_script(WEBAUTHN_WATCH_JS)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    state = {"rev": 0, "sig": None}

    def settle() -> None:
        for s in ("domcontentloaded", "networkidle"):
            try:
                page.wait_for_load_state(s, timeout=5000)
            except PlaywrightError:
                pass

    def passkey_requested() -> bool:
        try:
            return bool(page.evaluate(PASSKEY_JS))
        except PlaywrightError:
            return False

    def snapshot() -> None:
        try:
            fields = page.evaluate(EXTRACT_JS)
        except PlaywrightError:
            return  # 遷移中
        sig = json.dumps([page.url, [(f["id"], f["kind"], f["label"]) for f in fields], passkey_requested()])
        shot = page.screenshot(type="jpeg", quality=60)
        if sig != state["sig"]:  # 入力欄が変わったときだけ rev を進める（画面の文字だけの変化では進めない）
            state["rev"] += 1
            state["sig"] = sig
        _emit(
            {
                "event": "page",
                "rev": state["rev"],
                "url": page.url,
                "title": page.title(),
                "fields": fields,
                "screenshot": "data:image/jpeg;base64," + base64.b64encode(shot).decode(),
                "viewport": page.viewport_size,
                "passkey": passkey_requested(),
            }
        )

    def logged_in() -> bool:
        return _logged_in_url(cfg, page.url)

    try:
        page.goto(cfg.domain + cfg.login_path)
    except PlaywrightError as e:
        _emit({"event": "error", "message": f"ログインページを開けませんでした: {str(e).splitlines()[0]}"})
        return 1
    settle()
    if cfg.user_id and not logged_in():
        try:
            page.fill('input[name="username"]', cfg.user_id, timeout=2000)
        except PlaywrightError:
            pass

    deadline = time.time() + timeout_sec
    last_check = 0.0
    if not logged_in():
        snapshot()
    while time.time() < deadline:
        if logged_in():
            settle()
            cookies = ctx.cookies(cfg.domain)
            if KulmsClient(cfg.domain, cookies, cfg.login_path).is_logged_in():
                save_cookies(cfg.cookies_path, cookies)
                _emit({"event": "done"})
                return 0
            _emit({"event": "error", "message": "ログイン後のセッションを確認できませんでした"})
            return 1
        try:
            cmd = cmds.get(timeout=0.5)
        except queue.Empty:
            # ページ側の変化（自動遷移・同じ画面での入力欄の切り替え）を拾う
            if time.time() - last_check >= IDLE_CHECK_SEC:
                last_check = time.time()
                prev = state["sig"]
                try:
                    fields = page.evaluate(EXTRACT_JS)
                except PlaywrightError:
                    continue
                sig = json.dumps([page.url, [(f["id"], f["kind"], f["label"]) for f in fields], passkey_requested()])
                if sig != prev and not logged_in():
                    snapshot()
            continue

        kind = cmd.get("cmd")
        if kind == "cancel":
            _emit({"event": "error", "message": "中止しました"})
            return 1
        if cmd.get("rev") != state["rev"]:
            _emit({"event": "notice", "message": "画面が変わりました。もう一度入力してください。"})
            snapshot()
            continue
        try:
            if kind == "submit":
                for fid, value in (cmd.get("values") or {}).items():
                    loc = page.locator(f'[data-kulms-field="{fid}"]')
                    ftype = loc.evaluate("e => (e.getAttribute('type') || e.tagName).toLowerCase()")
                    if ftype in ("checkbox", "radio"):
                        loc.set_checked(bool(value), timeout=3000)
                    elif ftype == "select":
                        loc.select_option(str(value), timeout=3000)
                    else:
                        loc.fill(str(value), timeout=3000)
                if cmd.get("click"):
                    page.locator(f'[data-kulms-field="{cmd["click"]}"]').click(timeout=5000)
                else:
                    page.keyboard.press("Enter")
            elif kind == "click_at":
                page.mouse.click(float(cmd["x"]), float(cmd["y"]))
            else:
                continue
        except (PlaywrightError, KeyError, TypeError, ValueError) as e:
            _emit({"event": "notice", "message": f"操作できませんでした: {str(e).splitlines()[0][:200]}"})
        page.wait_for_timeout(500)
        settle()
        if not logged_in():
            snapshot()

    _emit({"event": "error", "message": "時間切れです。もう一度ログインしてください。"})
    return 1
