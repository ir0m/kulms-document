"""設定ファイルと保存先パスの管理。

設定は ``$XDG_CONFIG_HOME/kulms-document/config.json``（既定 ``~/.config/kulms-document``）に置く。
ファイルが無ければすべて既定値で動く。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path


def config_dir() -> Path:
    env = os.environ.get("KULMS_CONFIG_DIR")
    if env:
        return Path(env).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "kulms-document"


@dataclass
class Config:
    domain: str = "https://lms.gakusei.kyoto-u.ac.jp"
    login_path: str = "/portal/login"
    portal_path: str = "/portal"
    # SSO のユーザー名欄に自動入力する ID（任意）
    user_id: str = ""
    # 授業資料の保存先
    output_dir: str = str(Path.home() / "授業資料")
    # 同期対象から外すサイト（サイトID またはタイトルの部分一致）
    exclude_sites: list[str] = field(default_factory=list)
    # Playwright のブラウザチャンネル（"chrome" でシステムの Chrome を使う。空なら同梱 Chromium）
    browser_channel: str = ""

    @property
    def output_path(self) -> Path:
        return Path(self.output_dir).expanduser()

    @property
    def cookies_path(self) -> Path:
        return config_dir() / "cookies.json"

    @property
    def profile_dir(self) -> Path:
        return config_dir() / "browser-profile"

    @classmethod
    def load(cls) -> "Config":
        path = config_dir() / "config.json"
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self) -> Path:
        path = config_dir() / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        return path
