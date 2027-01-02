"""A publisher's file the register withholds is kept where no deployment's /d/ function looks."""

# ruff: noqa: N803 - the fake's arguments are named as boto3 names them

import hashlib
import io
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from botocore.exceptions import ClientError

from publicdata import r2
from publicdata import register as reg
from publicdata.__main__ import main

if TYPE_CHECKING:
    from collections.abc import Iterator

RAW = "publicdata-raw"
OLD, NEW = "wx/2026-09-03/source.csv", "wx/2026-12-04/source.csv"
MOVED = "_withheld/" + NEW


class Bucket:
    """The raw store: its objects' bytes, and what was done to them."""

    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.objects = dict(objects or {})
        self.puts: list[str] = []
        self.deleted: list[str] = []
        self.corrupt = False

    def get_paginator(self, name: str) -> object:
        bucket = self

        class Pages:
            def paginate(self, Bucket: str, Prefix: str) -> Iterator[dict[str, object]]:
                yield {
                    "Contents": [
                        {"Key": k, "Size": len(v), "ETag": ""}
                        for k, v in sorted(bucket.objects.items())
                        if k.startswith(Prefix)
                    ]
                }

        return Pages()

    def _get(self, key: str) -> bytes:
        if key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "GetObject")
        return self.objects[key]

    def download_file(self, bucket: str, key: str, dest: str) -> None:
        Path(dest).write_bytes(self._get(key))

    def get_object(self, Bucket: str, Key: str) -> dict[str, object]:
        return {"Body": io.BytesIO(self._get(Key))}

    def upload_file(self, path: str, bucket: str, key: str, ExtraArgs: object) -> None:
        self.objects[key] = Path(path).read_bytes()
        self.puts.append(key)

    def copy_object(self, Bucket: str, Key: str, CopySource: dict[str, str]) -> None:
        data = self._get(CopySource["Key"])
        self.objects[Key] = data[:-1] if self.corrupt else data

    def delete_object(self, Bucket: str, Key: str) -> None:
        del self.objects[Key]
        self.deleted.append(Key)


def _manifest(version: str, data: bytes) -> str:
    return json.dumps(
        {
            "dataset": "wx",
            "version": version,
            "as_at": "",
            "fetched_at": f"{version}T00:00:00+00:00",
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "filename": "a.csv",
            "encoding": "utf-8",
            "source": {},
            "licence": {},
        }
    )


def _store(tmp_path: Path, *versions: str, source: bool = True) -> Path:
    s = tmp_path / "store"
    for v in versions:
        d = s / "wx" / v
        d.mkdir(parents=True)
        (d / "manifest.json").write_text(_manifest(v, v.encode()))
        if source:
            (d / "source.csv").write_bytes(v.encode())
    return s


@pytest.fixture
def bucket(monkeypatch: pytest.MonkeyPatch) -> Bucket:
    ds = reg.parse(
        {
            "slug": "wx",
            "title": "W",
            "status": "backlog",
            "publisher": {"name": "Agency", "jurisdiction": "Cth"},
            "licence": {"id": "CC-BY-4.0"},
            "source": {"url": "https://example.gov.au/"},
            "source_withheld": {"since": "2026-12-04", "reason": "Why."},
        },
        "w",
    )
    fake = Bucket()
    monkeypatch.setattr(reg, "load", lambda _dir: [ds])
    monkeypatch.setattr(r2, "client", lambda: fake)
    monkeypatch.setattr("publicdata.__main__._committed_versions", lambda _dir: set())
    return fake


def test_the_site_cannot_form_a_withheld_key() -> None:
    # The function's only raw keys are <slug>/<date>/source.<ext>, slug in [a-z0-9-].
    served = re.compile(r"[a-z0-9-]+/\d{4}-\d{2}-\d{2}/source\.[a-z0-9]+")
    assert served.fullmatch(NEW)
    assert not served.fullmatch(MOVED)
    assert not r2.WITHHELD_PREFIX[0].isalnum()


def test_push_writes_a_withheld_file_under_the_withheld_prefix_alone(
    tmp_path: Path, bucket: Bucket
) -> None:
    s = _store(tmp_path, "2026-09-03", "2026-12-04")
    assert main(["store", "push", "--store", str(s)]) == 0
    assert sorted(bucket.puts) == [
        MOVED,
        "wx/2026-09-03/manifest.json",
        OLD,
        "wx/2026-12-04/manifest.json",
    ]


def test_pull_reads_the_withheld_key_and_the_ordinary_one_until_the_move(
    tmp_path: Path, bucket: Bucket
) -> None:
    s = _store(tmp_path, "2026-12-04", source=False)
    local = s / "wx" / "2026-12-04" / "source.csv"
    for key in (MOVED, NEW):
        bucket.objects = {key: b"2026-12-04"}
        local.unlink(missing_ok=True)
        assert main(["store", "pull", "--store", str(s)]) == 0
        assert local.read_bytes() == b"2026-12-04"
    assert bucket.puts == bucket.deleted == []
    # Wrong bytes at the withheld key stop the pull; the ordinary key does not stand in for them.
    bucket.objects = {MOVED: b"other", NEW: b"2026-12-04"}
    local.unlink()
    with pytest.raises(ValueError, match="does not match"):
        main(["store", "pull", "--store", str(s)])


def test_dist_push_publishes_nothing_while_a_withheld_file_is_at_the_ordinary_key(
    tmp_path: Path, bucket: Bucket, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = _store(tmp_path, "2026-09-03", "2026-12-04")
    monkeypatch.setattr("publicdata.__main__.STORE", s)
    man = tmp_path / "large" / "d" / "wx" / "v" / "2026-12-04" / "manifest.json"
    man.parent.mkdir(parents=True)
    man.write_text('{"source_withheld": "Why."}')
    bucket.objects = {OLD: b"2026-09-03", NEW: b"2026-12-04", MOVED: b"2026-12-04"}
    for extra in ([], ["--dated-only"]):
        with pytest.raises(SystemExit, match="nothing was uploaded"):
            main(["dist-push", "--large", str(tmp_path / "large"), *extra])
        assert bucket.puts == []
    # The version before keeps serving its file, so its key does not stop the push.
    del bucket.objects[NEW]
    assert main(["dist-push", "--large", str(tmp_path / "large"), "--dated-only"]) == 0
    assert bucket.puts == ["d/wx/v/2026-12-04/manifest.json"]


def test_store_push_uploads_nothing_while_a_withheld_file_is_at_the_ordinary_key(
    tmp_path: Path, bucket: Bucket
) -> None:
    s = _store(tmp_path, "2026-09-03", "2026-12-04")
    bucket.objects = {NEW: b"2026-12-04"}
    with pytest.raises(SystemExit, match="nothing was uploaded"):
        main(["store", "push", "--store", str(s)])
    assert bucket.puts == []


def test_the_move_takes_every_withheld_file_of_the_register(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # One entry withholds every version, the other the versions from a date.
    fake = Bucket(
        {
            "nsw-public-schools/2026-10-02/source.csv": b"n",
            "au-shark-incidents/2026-09-03/source.xlsx": b"a",
            "au-shark-incidents/2026-12-04/source.xlsx": b"b",
        }
    )
    monkeypatch.setattr(r2, "client", lambda: fake)
    assert main(["store", "withhold-move", "--store", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert [line.split()[2] for line in out.splitlines() if line.startswith("would move")] == [
        f"{RAW}/au-shark-incidents/2026-12-04/source.xlsx",
        f"{RAW}/nsw-public-schools/2026-10-02/source.csv",
    ]


def test_withhold_move_lists_unless_told_to_apply(
    tmp_path: Path, bucket: Bucket, capsys: pytest.CaptureFixture[str]
) -> None:
    s = _store(tmp_path, "2026-09-03", "2026-12-04")
    bucket.objects = {OLD: b"2026-09-03", NEW: b"2026-12-04"}
    assert main(["store", "withhold-move", "--store", str(s)]) == 0
    assert set(bucket.objects) == {OLD, NEW}
    assert f"would move {RAW}/{NEW} to {MOVED}" in capsys.readouterr().out
    for _ in range(2):  # A second run finds nothing left to do.
        assert main(["store", "withhold-move", "--store", str(s), "--apply"]) == 0
        assert bucket.objects == {OLD: b"2026-09-03", MOVED: b"2026-12-04"}
    assert bucket.deleted == [NEW]


def test_withhold_move_reads_the_raw_manifest_of_a_fetch_not_yet_merged(
    tmp_path: Path, bucket: Bucket
) -> None:
    bucket.objects = {
        NEW: b"2026-12-04",
        "wx/2026-12-04/manifest.json": _manifest("2026-12-04", b"2026-12-04").encode(),
    }
    assert main(["store", "withhold-move", "--store", str(tmp_path), "--apply"]) == 0
    assert bucket.objects[MOVED] == b"2026-12-04"
    assert bucket.deleted == [NEW]


@pytest.mark.parametrize("why", ["corrupt copy", "other bytes", "no manifest"])
def test_withhold_move_keeps_a_file_it_cannot_verify(
    tmp_path: Path, bucket: Bucket, why: str
) -> None:
    s = _store(tmp_path, *([] if why == "no manifest" else ["2026-12-04"]))
    bucket.corrupt = why == "corrupt copy"
    bucket.objects = {NEW: b"other" if why == "other bytes" else b"2026-12-04"}
    assert main(["store", "withhold-move", "--store", str(s), "--apply"]) == 1
    assert NEW in bucket.objects
    assert bucket.deleted == []
