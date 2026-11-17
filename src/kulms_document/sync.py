"""授業資料のローカル同期。

- 新しいファイルはダウンロードする
- 更新されていないファイルはスキップする（差分同期）
- KULMS 側で更新されたファイルは上書きする。ただしローカルで編集されていた場合は
  ``<名前>.local-YYYYmmdd-HHMMSS.<拡張子>`` に退避してから上書きする
- KULMS 側で削除されたファイルはローカルからは消さない

ダウンロード状態は ``<保存先>/.kulms/manifest.json`` に記録する。
"""

from __future__ import annotations

import html
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from .api import Entry, KulmsClient, SessionExpired, Site, sanitize

MANIFEST_VERSION = 1


@dataclass
class Stats:
    downloaded: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    skipped: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)


class Manifest:
    """relpath(保存先からの相対パス) → {"remote": 更新時刻, "local": 保存時の mtime}"""

    def __init__(self, root: Path):
        self.path = root / ".kulms" / "manifest.json"
        self.files: dict[str, dict] = {}
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.files = data.get("files", {})

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"version": MANIFEST_VERSION, "files": self.files}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)


def site_dirname(site: Site) -> str:
    return sanitize(site.title)


def save_site_index(root: Path, sites: list[Site]) -> Path:
    """``<保存先>/.kulms/sites.json`` にサイト ID・タイトル・フォルダ名を記録する。

    閲覧アプリなど外部のツールが、フォルダ名からではなく正確なタイトルで授業を扱えるようにする。
    以前に同期したサイトの記録は残す（今回の対象外でもフォルダは残っているため）。
    """
    path = root / ".kulms" / "sites.json"
    index: dict[str, dict] = {}
    if path.exists():
        for s in json.loads(path.read_text(encoding="utf-8")).get("sites", []):
            index[s["id"]] = s
    for s in sites:
        index[s.id] = {"id": s.id, "title": s.title, "dir": site_dirname(s)}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"version": 1, "sites": list(index.values())}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    os.replace(tmp, path)
    return path


def _link_html(url: str) -> str:
    u = html.escape(url, quote=True)
    return (
        "<!DOCTYPE html>\n<html>\n<head>\n"
        '<meta charset="UTF-8">\n'
        f'<meta http-equiv="refresh" content="0;url={u}">\n'
        f"<title>{u}</title>\n</head>\n<body>\n"
        f'<p>自動的に移動しない場合は <a href="{u}">こちら</a> をクリックしてください。</p>\n'
        "</body>\n</html>\n"
    )


def _backup_name(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return path.with_name(f"{path.stem}.local-{stamp}{path.suffix}")


def _needs_download(target: Path, entry: Entry, rec: dict | None) -> tuple[bool, bool]:
    """(ダウンロードが必要か, ローカル編集を退避すべきか) を返す。"""
    if not target.exists():
        return True, False
    local_mtime = target.stat().st_mtime
    if rec is None:
        # マニフェスト導入前のファイル・手動で置いたファイル: 更新時刻が一致すれば同一とみなす
        if entry.modified is not None and abs(local_mtime - entry.modified) < 2:
            return False, False
        return True, True
    remote_changed = entry.modified is not None and entry.modified != rec.get("remote")
    if not remote_changed:
        return False, False
    locally_edited = abs(local_mtime - rec.get("local", local_mtime)) >= 2
    return True, locally_edited


def sync_site(
    client: KulmsClient,
    site: Site,
    root: Path,
    manifest: Manifest,
    *,
    dry_run: bool = False,
    log=print,
) -> Stats:
    stats = Stats()
    site_dir = root / site_dirname(site)
    entries = client.contents(site)

    for entry in entries:
        target = site_dir / entry.relpath
        rel = target.relative_to(root).as_posix()

        if entry.kind == "folder":
            if not dry_run:
                target.mkdir(parents=True, exist_ok=True)
            continue

        if entry.kind == "link":
            content = _link_html(entry.link or entry.url)
            if target.exists() and target.read_text(encoding="utf-8", errors="replace") == content:
                stats.skipped += 1
                continue
            log(f"  + {rel}")
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            stats.downloaded.append(rel)
            continue

        rec = manifest.files.get(rel)
        need, backup = _needs_download(target, entry, rec)
        if not need:
            stats.skipped += 1
            if rec is None and not dry_run:
                mtime = target.stat().st_mtime
                manifest.files[rel] = {"remote": entry.modified, "local": mtime}
            continue

        is_update = target.exists()
        log(f"  {'~' if is_update else '+'} {rel}" + ("  (ローカル編集版を退避)" if backup else ""))
        if dry_run:
            (stats.updated if is_update else stats.downloaded).append(rel)
            continue

        try:
            _download(client, entry, target, backup)
        except SessionExpired:
            raise
        except Exception as e:  # 1 ファイルの失敗で全体を止めない
            stats.failed.append((rel, str(e)))
            log(f"  ! {rel}: {e}")
            continue
        manifest.files[rel] = {"remote": entry.modified, "local": target.stat().st_mtime}
        (stats.updated if is_update else stats.downloaded).append(rel)

    return stats


def _download(client: KulmsClient, entry: Entry, target: Path, backup: bool) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    try:
        with open(part, "wb") as f:
            for chunk in client.download(entry.url):
                f.write(chunk)
        if backup and target.exists():
            target.rename(_backup_name(target))
        os.replace(part, target)
    finally:
        if part.exists():
            part.unlink()
    if entry.modified is not None:
        os.utime(target, (time.time(), entry.modified))
