import os
from pathlib import Path, PurePosixPath

from kulms_document.api import Entry, Site, parse_contents, parse_modified, parse_sites, sanitize
from kulms_document.sync import Manifest, sync_site

D = "https://lms.gakusei.kyoto-u.ac.jp"
SID = "2026-110-1234-000"

SITES_XML = f"""<?xml version="1.0"?>
<site_collection>
  <site><id>{SID}</id><title>[2026前期月1]線形代数学A</title></site>
  <site><id>other</id><title>情報基礎</title></site>
</site_collection>""".encode()

# 子が親より先に並んでいても正しく扱えることを確認する
CONTENTS_XML = f"""<?xml version="1.0"?>
<content_collection>
  <content>
    <type>application/pdf</type><title>第1回 講義資料</title>
    <url>{D}/access/content/group/{SID}/%E8%AC%9B%E7%BE%A9/lec01.pdf</url>
    <container>/content/group/{SID}/講義/</container>
    <modifiedDate>20260410093000000</modifiedDate><size>11</size>
  </content>
  <content>
    <type>collection</type><title>講義資料: 前半</title>
    <url>{D}/access/content/group/{SID}/%E8%AC%9B%E7%BE%A9/</url>
    <container>/content/group/{SID}/</container>
    <modifiedDate>20260401000000000</modifiedDate>
  </content>
  <content>
    <type>collection</type><title>線形代数学A</title>
    <url>{D}/access/content/group/{SID}/</url>
    <container>/content/group/</container>
    <modifiedDate>20260401000000000</modifiedDate>
  </content>
  <content>
    <type>text/url</type><title>参考サイト</title>
    <url>{D}/access/content/group/{SID}/ref.URL</url>
    <container>/content/group/{SID}/</container>
    <webLinkUrl>https://example.com/?a=1&amp;b="2"</webLinkUrl>
    <modifiedDate>20260401000000000</modifiedDate>
  </content>
  <content>
    <type>application/pdf</type><title>syllabus.pdf</title>
    <url>{D}/access/content/group/{SID}/syllabus.pdf</url>
    <container>/content/group/{SID}/</container>
    <modifiedDate>20260401000000000</modifiedDate>
  </content>
  <content>
    <type>application/pdf</type><title>syllabus.pdf</title>
    <url>{D}/access/content/group/{SID}/syllabus-1.pdf</url>
    <container>/content/group/{SID}/</container>
    <modifiedDate>20260401000000000</modifiedDate>
  </content>
</content_collection>""".encode()


def test_sanitize():
    assert sanitize('a/b:c*?"<>|\\') == "a／b：c＊？”＜＞｜＼"
    assert sanitize("..") == "_"
    assert sanitize(" name. ") == "name"


def test_parse_modified():
    assert parse_modified("19700101000001000") == 1.0
    assert parse_modified("bad") is None


def test_parse_sites():
    assert parse_sites(SITES_XML) == [
        Site(SID, "[2026前期月1]線形代数学A"),
        Site("other", "情報基礎"),
    ]


def test_parse_contents_paths():
    entries = {e.relpath.as_posix(): e for e in parse_contents(CONTENTS_XML, SID)}
    assert set(entries) == {
        "講義資料： 前半",
        "講義資料： 前半/第1回 講義資料.pdf",
        "参考サイト.html",
        "syllabus.pdf",
        "syllabus (2).pdf",
    }
    assert entries["講義資料： 前半"].kind == "folder"
    assert entries["参考サイト.html"].kind == "link"
    assert entries["参考サイト.html"].link == 'https://example.com/?a=1&b="2"'
    assert entries["講義資料： 前半/第1回 講義資料.pdf"].size == 11


class FakeClient:
    def __init__(self, entries, data):
        self.entries, self.data, self.calls = entries, data, []

    def contents(self, site):
        return self.entries

    def download(self, url):
        self.calls.append(url)
        yield self.data[url]


def _entry(modified):
    return Entry("file", PurePosixPath("a.pdf"), "u", modified)


def test_sync_incremental_and_update(tmp_path: Path):
    site = Site(SID, "線形代数")
    client = FakeClient([_entry(1000.0)], {"u": b"v1"})
    m = Manifest(tmp_path)

    st = sync_site(client, site, tmp_path, m, log=lambda *_: None)
    target = tmp_path / "線形代数" / "a.pdf"
    assert st.downloaded == ["線形代数/a.pdf"]
    assert target.read_bytes() == b"v1"
    assert target.stat().st_mtime == 1000.0

    # 変更なし → スキップ
    st = sync_site(client, site, tmp_path, m, log=lambda *_: None)
    assert st.skipped == 1 and len(client.calls) == 1

    # リモート更新（ローカル未編集）→ 上書き、退避なし
    client.entries, client.data = [_entry(2000.0)], {"u": b"v2"}
    st = sync_site(client, site, tmp_path, m, log=lambda *_: None)
    assert st.updated == ["線形代数/a.pdf"]
    assert target.read_bytes() == b"v2"
    assert sorted(p.name for p in target.parent.iterdir()) == ["a.pdf"]

    # ローカル編集 + リモート更新 → 編集版を退避して上書き
    target.write_bytes(b"my notes")
    os.utime(target, (5000.0, 5000.0))
    client.entries, client.data = [_entry(3000.0)], {"u": b"v3"}
    sync_site(client, site, tmp_path, m, log=lambda *_: None)
    assert target.read_bytes() == b"v3"
    backups = [p for p in target.parent.iterdir() if ".local-" in p.name]
    assert len(backups) == 1 and backups[0].read_bytes() == b"my notes"

    # マニフェストが永続化される
    m.save()
    assert "線形代数/a.pdf" in Manifest(tmp_path).files


def test_site_index_merges(tmp_path: Path):
    import json

    from kulms_document.sync import save_site_index

    save_site_index(tmp_path, [Site("a", "[2026前期月1]A: 演習"), Site("b", "B")])
    save_site_index(tmp_path, [Site("a", "[2026前期月1]A改")])
    data = json.loads((tmp_path / ".kulms" / "sites.json").read_text(encoding="utf-8"))
    assert data["sites"] == [
        {"id": "a", "title": "[2026前期月1]A改", "dir": "[2026前期月1]A改"},
        {"id": "b", "title": "B", "dir": "B"},
    ]


def test_sync_dry_run_writes_nothing(tmp_path: Path):
    client = FakeClient([_entry(1000.0)], {"u": b"v1"})
    st = sync_site(client, Site(SID, "x"), tmp_path, Manifest(tmp_path), dry_run=True, log=lambda *_: None)
    assert st.downloaded == ["x/a.pdf"]
    assert not any(tmp_path.iterdir())
    assert client.calls == []
