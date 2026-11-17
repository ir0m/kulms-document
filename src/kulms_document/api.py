"""KULMS (Sakai) の Entity Broker API (``/direct/...``) クライアントとレスポンス解析。"""

from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Iterable, Iterator
from urllib.parse import unquote, urlparse

import requests

USER_AGENT = "Mozilla/5.0 (kulms-document)"
SITE_PAGE_LIMIT = 50
CONTENT_ROOT = "/content/group/"
ACCESS_PREFIX = "/access"


class SessionExpired(Exception):
    """ログインセッションが無い / 切れている。"""


@dataclass(frozen=True)
class Site:
    id: str
    title: str


@dataclass(frozen=True)
class Entry:
    """サイト内のリソース 1 件。``relpath`` はサイトフォルダからの相対パス。"""

    kind: str  # "folder" | "file" | "link"
    relpath: PurePosixPath
    url: str  # 絶対 URL（ダウンロード元）
    modified: float | None  # UNIX 時刻 (UTC)
    size: int | None = None
    link: str = ""  # kind == "link" のときのリンク先


# ---------------------------------------------------------------------------
# ファイル名・日時のユーティリティ
# ---------------------------------------------------------------------------

_SANITIZE = str.maketrans(
    {
        ":": "：",
        "*": "＊",
        "?": "？",
        '"': "”",
        "<": "＜",
        ">": "＞",
        "|": "｜",
        "/": "／",
        "\\": "＼",
    }
)


def sanitize(name: str) -> str:
    """Windows/macOS/Linux で使えるファイル名にする（禁止文字は全角に置換）。"""
    name = name.translate(_SANITIZE)
    name = "".join(ch for ch in name if ch >= " ")  # 制御文字除去
    name = name.strip().rstrip(".")
    if name in ("", ".", ".."):
        name = "_"
    return name


def parse_modified(value: str | None) -> float | None:
    """Sakai の ``yyyyMMddHHmmssfff`` (UTC) を UNIX 時刻にする。"""
    if not value:
        return None
    try:
        dt = datetime.strptime(value[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return dt.timestamp()


def _text(el: ET.Element, tag: str) -> str:
    child = el.find(tag)
    return (child.text or "").strip() if child is not None else ""


def _content_key(path: str) -> str:
    """``/content/group/<site>/a/b/`` や ``.../access/content/group/<site>/a/b/`` → ``<site>/a/b``。"""
    path = unquote(urlparse(path).path if "://" in path else path)
    if path.startswith(ACCESS_PREFIX + "/"):
        path = path[len(ACCESS_PREFIX) :]
    if path.startswith(CONTENT_ROOT):
        path = path[len(CONTENT_ROOT) :]
    return path.strip("/")


# ---------------------------------------------------------------------------
# XML 解析（ネットワーク非依存。テスト対象）
# ---------------------------------------------------------------------------


def parse_sites(xml: bytes) -> list[Site]:
    root = ET.fromstring(xml)
    sites = []
    for el in root.iter("site"):
        sid, title = _text(el, "id"), _text(el, "title")
        if sid and title:
            sites.append(Site(sid, title))
    return sites


def parse_contents(xml: bytes, site_id: str) -> list[Entry]:
    """``/direct/content/site/{id}.xml`` を解析し、ローカルの相対パスを割り当てる。

    フォルダ名・ファイル名は URL ではなく表示タイトル（title）を使う。
    サイトのルートフォルダ自体はサイトフォルダに対応させる。
    """
    root = ET.fromstring(xml)
    items = [el for el in root.iter("content") if el.find("url") is not None]

    def depth(el: ET.Element) -> int:
        return _content_key(_text(el, "url")).count("/")

    # 親フォルダを先に処理するため、URL の深さ順に並べる
    items.sort(key=depth)

    folder_map: dict[str, PurePosixPath] = {site_id: PurePosixPath(".")}
    used: set[PurePosixPath] = set()
    entries: list[Entry] = []

    def parent_of(el: ET.Element, key: str) -> PurePosixPath:
        container = _content_key(_text(el, "container"))
        if not container:
            container = key.rsplit("/", 1)[0] if "/" in key else ""
        if container in folder_map:
            return folder_map[container]
        # 親が一覧に無い場合は URL のパス構成をそのまま使う
        parts = container.split("/")[1:] if container.startswith(site_id) else container.split("/")
        return PurePosixPath(".", *(sanitize(p) for p in parts if p))

    def unique(path: PurePosixPath) -> PurePosixPath:
        if path not in used:
            used.add(path)
            return path
        stem, suffix = path.stem, path.suffix
        n = 2
        while True:
            cand = path.with_name(f"{stem} ({n}){suffix}")
            if cand not in used:
                used.add(cand)
                return cand
            n += 1

    for el in items:
        url = _text(el, "url")
        key = _content_key(url)
        if key == site_id:
            continue  # サイトルート
        kind_raw = _text(el, "type")
        title = _text(el, "title") or PurePosixPath(key).name
        modified = parse_modified(_text(el, "modifiedDate"))
        size_text = _text(el, "size")
        size = int(size_text) if size_text.isdigit() else None
        parent = parent_of(el, key)

        if kind_raw == "collection":
            path = unique(parent / sanitize(title))
            folder_map[key] = path
            entries.append(Entry("folder", path, url, modified))
        elif kind_raw == "text/url":
            name = sanitize(title)
            if not name.lower().endswith(".html"):
                name += ".html"
            path = unique(parent / name)
            entries.append(Entry("link", path, url, modified, link=_text(el, "webLinkUrl")))
        else:
            name = sanitize(title)
            # タイトルに拡張子が無ければ URL 側の拡張子を補う
            ext = PurePosixPath(key).suffix
            if ext and not name.lower().endswith(ext.lower()):
                name += ext
            path = unique(parent / name)
            entries.append(Entry("file", path, url, modified, size=size))
    return entries


# ---------------------------------------------------------------------------
# HTTP クライアント
# ---------------------------------------------------------------------------


def load_cookies(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def save_cookies(path: Path, cookies: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cookies, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def import_browser_cookies(raw: object, domain: str) -> list[dict]:
    """ブラウザ拡張機能から受け取った Cookie を検査し、KULMS のドメインのものだけを保存形式にする。"""
    if isinstance(raw, dict):
        raw = raw.get("cookies")
    if not isinstance(raw, list):
        raise ValueError("Cookie の一覧ではありません")
    host = urlparse(domain).hostname or ""
    result = []
    for c in raw:
        if not isinstance(c, dict):
            continue
        name, value = c.get("name"), c.get("value")
        cdomain = str(c.get("domain") or host)
        if not isinstance(name, str) or not isinstance(value, str) or not name:
            continue
        if cdomain.lstrip(".") != host and not host.endswith("." + cdomain.lstrip(".")):
            continue  # KULMS 以外のサイトの Cookie は受け取らない
        result.append({"name": name, "value": value, "domain": cdomain, "path": str(c.get("path") or "/")})
    if not result:
        raise ValueError("KULMS の Cookie がありません。ブラウザで KULMS にログインしてから送ってください")
    return result


class KulmsClient:
    def __init__(self, domain: str, cookies: Iterable[dict], login_path: str = "/portal/login"):
        self.domain = domain.rstrip("/")
        self.host = urlparse(self.domain).hostname
        self.login_path = login_path
        self.http = requests.Session()
        self.http.headers["User-Agent"] = USER_AGENT
        for c in cookies:
            self.http.cookies.set(
                c["name"], c["value"], domain=c.get("domain", ""), path=c.get("path", "/")
            )

    def _check(self, resp: requests.Response) -> requests.Response:
        final = urlparse(resp.url)
        if final.hostname != self.host or final.path.startswith(self.login_path):
            raise SessionExpired(f"ログインページへリダイレクトされました: {resp.url}")
        if resp.status_code in (401, 403):
            raise SessionExpired(f"HTTP {resp.status_code}: {resp.url}")
        resp.raise_for_status()
        return resp

    def get(self, path_or_url: str, **kwargs) -> requests.Response:
        url = path_or_url if "://" in path_or_url else self.domain + path_or_url
        kwargs.setdefault("timeout", 60)
        return self._check(self.http.get(url, **kwargs))

    def get_xml(self, path: str) -> bytes:
        resp = self.get(path)
        body = resp.content
        if body.lstrip()[:1] != b"<" or b"<html" in body[:500].lower():
            raise SessionExpired(f"XML ではない応答を受信しました: {path}")
        return body

    def is_logged_in(self) -> bool:
        try:
            root = ET.fromstring(self.get_xml("/direct/session/current.xml"))
        except (SessionExpired, requests.RequestException, ET.ParseError):
            return False
        return bool(_text(root, "userId") or _text(root, "userEid"))

    def sites(self) -> list[Site]:
        result: list[Site] = []
        seen: set[str] = set()
        start = 0
        while True:
            xml = self.get_xml(f"/direct/site.xml?_limit={SITE_PAGE_LIMIT}&_start={start}")
            page = parse_sites(xml)
            new = [s for s in page if s.id not in seen]
            for s in new:
                seen.add(s.id)
                result.append(s)
            if len(page) < SITE_PAGE_LIMIT or not new:
                break
            start += SITE_PAGE_LIMIT
        return result

    def contents(self, site: Site) -> list[Entry]:
        return parse_contents(self.get_xml(f"/direct/content/site/{site.id}.xml"), site.id)

    def download(self, url: str) -> Iterator[bytes]:
        resp = self.get(url, stream=True, timeout=300)
        try:
            yield from resp.iter_content(chunk_size=1 << 16)
        finally:
            resp.close()
