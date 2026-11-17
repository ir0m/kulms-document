"""ブラウザ拡張機能から受け取った Cookie の取り込み（kulms import-cookies）。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from kulms_document.api import import_browser_cookies
from test_remote import fake_kulms  # noqa: F401  (fixture)

D = "https://lms.gakusei.kyoto-u.ac.jp"


def test_import_filters_other_sites():
    got = import_browser_cookies(
        {"cookies": [
            {"name": "JSESSIONID", "value": "a", "domain": "lms.gakusei.kyoto-u.ac.jp", "path": "/"},
            {"name": "AWSALB", "value": "b", "domain": ".lms.gakusei.kyoto-u.ac.jp"},
            {"name": "shared", "value": "c", "domain": ".kyoto-u.ac.jp"},
            {"name": "evil", "value": "d", "domain": "example.com"},
            {"name": "evil2", "value": "e", "domain": "lms.gakusei.kyoto-u.ac.jp.example.com"},
            {"name": 1, "value": "f"},
            "junk",
        ]},
        D,
    )
    assert [c["name"] for c in got] == ["JSESSIONID", "AWSALB", "shared"]
    assert got[1]["path"] == "/"


@pytest.mark.parametrize("raw", [None, {}, {"cookies": "x"}, {"cookies": []}, {"cookies": [{"name": "a", "value": "b", "domain": "example.com"}]}])
def test_import_rejects(raw):
    with pytest.raises(ValueError):
        import_browser_cookies(raw, D)


def run_import(cfg_dir: Path, payload) -> tuple[int, dict]:
    env = {**os.environ, "KULMS_CONFIG_DIR": str(cfg_dir)}
    p = subprocess.run(
        [sys.executable, "-m", "kulms_document.cli", "import-cookies"],
        input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=60,
    )
    return p.returncode, json.loads(p.stdout)


def test_import_cookies_cli(fake_kulms: Path):  # noqa: F811
    host = "127.0.0.1"
    code, out = run_import(fake_kulms, {"cookies": [{"name": "JSESSIONID", "value": "stale", "domain": host}]})
    assert (code, out["logged_in"]) == (2, False) and "ログインしていません" in out["error"]
    assert not (fake_kulms / "cookies.json").exists()

    code, out = run_import(fake_kulms, {"cookies": [{"name": "JSESSIONID", "value": "ok", "domain": host}]})
    assert (code, out) == (0, {"logged_in": True})
    saved = json.loads((fake_kulms / "cookies.json").read_text(encoding="utf-8"))
    assert saved == [{"name": "JSESSIONID", "value": "ok", "domain": host, "path": "/"}]


@pytest.mark.parametrize("firefox,prefix", [(False, "kulms-login-extension/"), (True, "")])
def test_extension_zip_layout(tmp_path: Path, firefox, prefix):
    import zipfile

    out = tmp_path / "ext.zip"
    args = [sys.executable, "-m", "kulms_document.cli", "extension-zip", "-o", str(out)] + (["--firefox"] if firefox else [])
    assert subprocess.run(args, capture_output=True, timeout=60).returncode == 0
    names = set(zipfile.ZipFile(out).namelist())
    # Firefox は manifest.json が zip の最上位に無いと読み込めない
    assert {prefix + n for n in ("manifest.json", "popup.html", "popup.js")} == names
    manifest = json.loads(zipfile.ZipFile(out).read(prefix + "manifest.json"))
    assert manifest["browser_specific_settings"]["gecko"]["id"]
