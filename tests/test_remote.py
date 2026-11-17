"""``kulms login --remote`` を、ローカルの偽 SSO（ID/パスワード → 同じ画面でワンタイムパスワード → ポータル）で検査する。"""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

LOGIN_HTML = """<!doctype html><html><body>
<form id="step1" onsubmit="event.preventDefault();
  if (u.value==='alice' && p.value==='pw') { step1.style.display='none'; step2.style.display='block'; }
  else { msg.textContent='ID またはパスワードが違います'; }">
  <table><tr><th>ECS-ID</th><td><input name="username" id="u"></td></tr>
  <tr><th>パスワード</th><td><input type="password" name="password" id="p"></td></tr></table>
  <button type="submit">ログイン</button>
  <button type="button" id="pk" onclick="navigator.credentials.get({publicKey:{challenge:new Uint8Array(32),timeout:1000}}).catch(()=>{})">パスキーを使う</button>
</form>
<script>
  // 入力欄の自動補完としてのパスキー要求（数えない）
  if (window.PublicKeyCredential) navigator.credentials.get({mediation:'conditional', publicKey:{challenge:new Uint8Array(32)}}).catch(()=>{});
</script>
<form id="step2" style="display:none" onsubmit="event.preventDefault();
  if (otp.value==='123456') { document.cookie='JSESSIONID=ok; path=/'; location.href='/portal'; }">
  <label for="otp">ワンタイムパスワード</label><input name="otp" id="otp">
  <button type="submit">確認</button>
</form>
<p id="msg"></p></body></html>"""


class FakeKulms(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/portal/login":
            return self._send(302, "", headers=[("Location", "/sso/login")])
        if self.path == "/sso/login":
            return self._send(200, LOGIN_HTML)
        if self.path == "/portal":
            return self._send(200, "<p>portal</p>")
        if self.path == "/direct/session/current.xml":
            ok = "JSESSIONID=ok" in (self.headers.get("Cookie") or "")
            return self._send(200, f"<session><userId>{'u1' if ok else ''}</userId></session>", "text/xml")
        self._send(404, "")


@pytest.fixture
def fake_kulms(tmp_path: Path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeKulms)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    (cfg_dir / "config.json").write_text(
        json.dumps({"domain": f"http://127.0.0.1:{server.server_port}"}), encoding="utf-8"
    )
    yield cfg_dir
    server.shutdown()


class Remote:
    def __init__(self, cfg_dir: Path):
        env = {**os.environ, "KULMS_CONFIG_DIR": str(cfg_dir)}
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "kulms_document.cli", "login", "--remote", "--timeout", "60"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env,
        )

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def next(self, event=None):
        while True:
            line = self.proc.stdout.readline()
            assert line, "remote login ended unexpectedly"
            msg = json.loads(line)
            if event is None or msg["event"] == event or msg["event"] in ("done", "error"):
                return msg


def _browser_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _browser_available(), reason="Playwright の Chromium が無い")


def by_label(page, text):
    return next(f for f in page["fields"] if text in f["label"])


def test_remote_login_with_otp(fake_kulms: Path):
    r = Remote(fake_kulms)
    try:
        page = r.next("page")
        assert page["screenshot"].startswith("data:image/jpeg;base64,")
        kinds = {f["kind"] for f in page["fields"]}
        assert {"text", "password", "button"} <= kinds
        user, pw, btn = by_label(page, "ECS-ID"), by_label(page, "パスワード"), by_label(page, "ログイン")
        assert pw["kind"] == "password" and "value" not in pw

        # 古い rev の操作は拒否される
        r.send({"cmd": "submit", "rev": page["rev"] - 1, "values": {}, "click": btn["id"]})
        assert r.next()["event"] == "notice"
        page = r.next("page")

        # 間違ったパスワード → 同じ入力欄のまま（rev は変わらない）
        r.send({"cmd": "submit", "rev": page["rev"], "values": {user["id"]: "alice", pw["id"]: "bad"}, "click": btn["id"]})
        again = r.next("page")
        assert again["rev"] == page["rev"]

        # 正しいパスワード → 同じ URL のまま OTP 欄に切り替わる
        r.send({"cmd": "submit", "rev": page["rev"], "values": {user["id"]: "alice", pw["id"]: "pw"}, "click": btn["id"]})
        page = r.next("page")
        otp = by_label(page, "ワンタイムパスワード")
        assert otp["kind"] == "text" and otp["numeric"]

        # OTP を Enter で送信 → ポータル → Cookie 保存
        r.send({"cmd": "submit", "rev": page["rev"], "values": {otp["id"]: "123456"}, "click": None})
        assert r.next("done")["event"] == "done"
        assert r.proc.wait(timeout=30) == 0
        cookies = json.loads((fake_kulms / "cookies.json").read_text(encoding="utf-8"))
        assert any(c["name"] == "JSESSIONID" and c["value"] == "ok" for c in cookies)
        assert oct((fake_kulms / "cookies.json").stat().st_mode & 0o777) == "0o600"
    finally:
        r.proc.kill()


def test_remote_cancel(fake_kulms: Path):
    r = Remote(fake_kulms)
    try:
        r.next("page")
        r.send({"cmd": "cancel"})
        assert r.next()["event"] == "error"
        assert r.proc.wait(timeout=30) == 1
        assert not (fake_kulms / "cookies.json").exists()
    finally:
        r.proc.kill()


def test_remote_detects_passkey(fake_kulms: Path):
    r = Remote(fake_kulms)
    try:
        page = r.next("page")
        assert page["passkey"] is False  # 自動補完としての要求は数えない
        r.send({"cmd": "submit", "rev": page["rev"], "values": {}, "click": by_label(page, "パスキー")["id"]})
        page = r.next("page")
        while not page["passkey"]:
            page = r.next("page")
        assert page["passkey"] is True
        r.send({"cmd": "cancel"})
    finally:
        r.proc.kill()
