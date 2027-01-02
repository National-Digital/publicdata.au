"""Move bytes between local trees and R2 over the S3 API.

Most objects are immutable once written, so an existing key is skipped. A key the caller marks
mutable is uploaded again when its bytes differ: by the listing's ETag, which is the MD5 of a
single-part upload, or else by the SHA-256 stored with the object. The S3 access key
is the Cloudflare API token id and the secret is the SHA-256 of the token, which is how R2 maps
account tokens onto S3 credentials.

A dated text file is stored gzipped (see stored_gzipped): marked with Content-Encoding gzip,
with the size and SHA-256 of its decoded bytes as metadata. Parquet, DuckDB, SQLite and the
other binary formats stay as written, since readers ask them for byte ranges.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pyarrow as pa
import pyarrow.parquet as pq

from . import store as st
from .catalogue import SLUG as CATALOGUE
from .serialise.profile import follows, layout_body, layout_key

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from collections.abc import Set as AbstractSet
    from typing import NotRequired, TypedDict

    from botocore.exceptions import ClientError
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import HeadObjectOutputTypeDef

    from .serialise.profile import Layout

    class UploadArgs(TypedDict):
        """An upload's ExtraArgs, which a conditional PUT takes as keywords."""

        ContentType: str
        Metadata: dict[str, str]
        ContentEncoding: NotRequired[str]

    class SharedReport(TypedDict):
        objects: int
        heads: int
        gone: int
        unhashed: int
        bytes: int
        copies: int
        saved: int
        across: int
        by_ext: dict[str, list[int]]

    # The state, bytes before and after, and the ETag and gzipped SHA-256 now stored.
    type Restored = tuple[str, int, int, str | None, str | None]

TYPES = {
    ".parquet": "application/vnd.apache.parquet",
    ".sqlite": "application/vnd.sqlite3",
    ".ndjson": "application/x-ndjson",
    ".geojson": "application/geo+json",
    ".zst": "application/zstd",
    ".json": "application/json",
    ".csv": "text/csv; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".arrow": "application/vnd.apache.arrow.file",
    ".gpkg": "application/geopackage+sqlite3",
    ".pmtiles": "application/vnd.pmtiles",
    ".gz": "application/gzip",
    ".sql": "application/sql; charset=utf-8",
}

VERSIONED = re.compile(r"(^|/)v/\d{4}-\d{2}-\d{2}/")
PARTITION = re.compile(r"^(d/[^/]+/v/\d{4}-\d{2}-\d{2}/)by/")


def client() -> S3Client:
    import boto3  # noqa: PLC0415 - the deploy extra
    from botocore.config import Config  # noqa: PLC0415 - the deploy extra

    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    token_id = os.environ.get("CLOUDFLARE_API_TOKEN_ID")
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
    if not token or not token_id or not account:
        sys.exit(
            "CLOUDFLARE_API_TOKEN, CLOUDFLARE_API_TOKEN_ID and CLOUDFLARE_ACCOUNT_ID are needed for R2"
        )
    return boto3.client(
        "s3",
        endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
        aws_access_key_id=token_id,
        aws_secret_access_key=hashlib.sha256(token.encode()).hexdigest(),
        region_name="auto",
        # Otherwise botocore sends a single-part upload as aws-chunked, which R2 keeps in the
        # object's Content-Encoding beside gzip.
        config=Config(
            signature_version="s3v4",
            retries={"max_attempts": 5},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def _etags(s3: S3Client, bucket: str, prefix: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        out.update((o["Key"], o.get("ETag", "").strip('"')) for o in page.get("Contents", []))
    return out


def _md5(p: Path) -> str:
    h = hashlib.md5(usedforsecurity=False)
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# Stored gzipped. The binary formats, SQLite among them, are left for readers that range over
# them, and the publisher's file is served from the raw store as fetched.
GZIP_SUFFIXES = (".csv", ".ndjson", ".json", ".geojson", ".sql", ".md", ".txt")
GZIP_MIN = 1024
GZIP_LEVEL = 6
GZIP_MAGIC = b"\x1f\x8b"


RAW_BUCKET = "publicdata-raw"
# Withheld publishers' files. Every deployment of /d/ reads <slug>/<date>/source.<ext> alone, with
# the slug in [a-z0-9-], so none of them can form a key that starts with an underscore.
WITHHELD_PREFIX = "_withheld/"
# The slashes in <slug>/<date>/<file>.
RAW_DEPTH = 2
# The query layer's own files, which it reads by range.
NEVER_GZIPPED = ("_q/",)


def stored_gzipped(key: str, size: int) -> bool:
    name = key.rsplit("/", 1)[-1]
    return (
        not key.startswith(NEVER_GZIPPED)
        and dated_file(key)
        and name.endswith(GZIP_SUFFIXES)
        and not name.startswith("source.")
        and size >= GZIP_MIN
    )


def is_gzip(encoding: str | None) -> bool:
    """Content-Encoding is a list of tokens, such as gzip,aws-chunked."""
    return "gzip" in [t.strip().lower() for t in (encoding or "").split(",")]


def gzip_to(src: Path, dest: Path) -> None:
    """Gzip src to dest with no name and no mtime, so the bytes are a function of the input.

    At the level the csv.gz writer uses, a CSV gzips to its data.csv.gz byte for byte.
    """
    with (
        src.open("rb") as f,
        dest.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=GZIP_LEVEL) as gz,
    ):
        shutil.copyfileobj(f, gz, 1 << 20)


def gunzip_to(src: Path, dest: Path) -> None:
    with gzip.open(src, "rb") as gz, dest.open("wb") as out:
        shutil.copyfileobj(gz, out, 1 << 20)


def versioned(key: str) -> bool:
    return bool(VERSIONED.search(key))


def dated_file(key: str) -> bool:
    """Whether a key is a dated version's file or a version's query copy.

    A dated version's file never changes, and push rewrites a query copy only when its layout
    changes. A dated page says whether it is the newest, so it may.
    """
    if key.startswith("_q/"):
        return True
    return versioned(key) and not key.endswith(("/index.html", "/index.md"))


def _scope(key: str, prefix: str) -> str:
    """The listing a key is looked up in: its dataset's directory, or the query copies."""
    if key.startswith("d/"):
        return "/".join(key.split("/")[:2]) + "/"
    return "_q/" if key.startswith("_q/") else prefix


class _Ranged(io.RawIOBase):
    """An object read by byte range, so a Parquet footer is read without the whole file."""

    def __init__(self, s3: S3Client, bucket: str, key: str) -> None:
        self.s3, self.bucket, self.key, self.pos = s3, bucket, key, 0
        self.size = s3.head_object(Bucket=bucket, Key=key)["ContentLength"]

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self.pos = (0, self.pos, self.size)[whence] + offset
        return self.pos

    def readinto(self, b: bytearray | memoryview) -> int:  # type: ignore[override]  # io hands readinto a bytearray or a memoryview
        n = min(len(b), self.size - self.pos)
        if n <= 0:
            return 0
        rng = f"bytes={self.pos}-{self.pos + n - 1}"
        got = self.s3.get_object(Bucket=self.bucket, Key=self.key, Range=rng)["Body"].read()
        b[: len(got)] = got
        self.pos += len(got)
        return len(got)


def _follows(
    s3: S3Client, bucket: str, key: str, lay: Layout, etags: dict[str, str]
) -> bool | None:
    """Whether the query copy R2 holds at key follows layout lay.

    True or False comes from the record beside it, which the listing settles, or, for a copy
    written before records were kept, from its footer, None meaning it follows but has no record
    yet.
    """
    mark = layout_key(key)
    if mark in etags:
        return etags[mark] == hashlib.md5(layout_body(lay), usedforsecurity=False).hexdigest()
    try:
        with _Ranged(s3, bucket, key) as f:
            meta = pq.read_metadata(f)  # type: ignore[arg-type]  # pyarrow reads any file object; its stubs name only IO
            return None if follows(meta, lay) else False
    except pa.ArrowInvalid:
        return False


def _record(s3: S3Client, bucket: str, key: str, lay: Layout) -> None:
    s3.put_object(
        Bucket=bucket, Key=layout_key(key), Body=layout_body(lay), ContentType=TYPES[".json"]
    )


# A single-part upload's ETag is its MD5 in hex; a multipart one carries a dash.
MD5_HEX = 32


def push(  # noqa: PLR0913 - the options are keyword-only and named at each call
    root: Path,
    bucket: str,
    prefix: str = "",
    replace: tuple[str, ...] = (),
    *,
    immutable: Callable[[str], bool] = lambda _key: True,
    expect: Sequence[str] = (),
    include: Callable[[str], bool] = lambda _key: True,
    layouts: dict[str, Layout] | None = None,
) -> int:
    """Upload every file under root that include accepts.

    An existing immutable key is skipped unless it starts with one of the replace prefixes, which
    name the versions whose serialisation was rebuilt on purpose; the version notes for such a
    rebuild come from the pull request that made the fix. Every key in expect, which a cached
    build left out, must already be in the bucket, or nothing is uploaded.

    With layouts, each dataset's layout (`profile.layout`), a query copy is uploaded again only
    when the copy R2 holds follows another, and every query copy in expect must follow its
    dataset's.
    """
    s3 = client()
    files = sorted(x for x in root.rglob("*") if x.is_file())
    files = [p for p in files if include(prefix + str(p.relative_to(root)).replace(os.sep, "/"))]
    keys = [prefix + str(p.relative_to(root)).replace(os.sep, "/") for p in files]
    # One listing per dataset directory and one of the query copies, a page per thousand keys.
    scopes = sorted({_scope(k, prefix) for k in [*keys, *expect]})
    etags: dict[str, str] = {}
    for sc in scopes:
        etags |= _etags(s3, bucket, sc)
    existing = set(etags)
    check_expected(expect, existing, replace)
    check_partitions(keys, existing, replace)

    def layout_of(key: str) -> Layout | None:
        if layouts is None or not key.startswith("_q/"):
            return None
        if key.split("/")[1] not in layouts:
            sys.exit(f"{key} is a query copy of a dataset the register does not hold")
        return layouts[key.split("/")[1]]

    wrong = [k for p, k in zip(files, keys, strict=True) if not _built_to(p, layout_of(k))]
    if wrong:
        sys.exit(
            f"{len(wrong)} query copies in the tree do not follow their entry's layout, e.g. "
            + ", ".join(wrong[:5])
        )
    queries = [(k, lay) for k in expect if (lay := layout_of(k)) is not None]
    with ThreadPoolExecutor(WORKERS) as pool:
        kept = list(pool.map(lambda q: _follows(s3, bucket, q[0], q[1], etags), queries))
    stale = [k for (k, _), ok in zip(queries, kept, strict=True) if ok is False]
    if stale:
        sys.exit(
            f"{len(stale)} query copies the cached build left out follow another layout in R2, e.g. "
            + ", ".join(stale[:5])
            + "; build without the cache so they are written again"
        )
    with ThreadPoolExecutor(WORKERS) as pool:
        unrecorded = [q for q, ok in zip(queries, kept, strict=True) if ok is None]
        list(pool.map(lambda q: _record(s3, bucket, *q), unrecorded))
    n = 0
    tmp = Path(tempfile.mkdtemp(prefix="dist-push-"))
    gzipped: dict[str, str] = {}
    try:
        for p, key in zip(files, keys, strict=True):
            if (lay := layout_of(key)) is not None:
                n += _push_query(s3, bucket, p, key, lay, etags=etags)
                continue
            n += _push_one(
                s3,
                bucket,
                p,
                key,
                existing=existing,
                etags=etags,
                replace=replace,
                immutable=immutable,
                tmp=tmp,
                gzipped=gzipped,
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return n


def _push_one(  # noqa: PLR0913 - the options are keyword-only and named at each call
    s3: S3Client,
    bucket: str,
    p: Path,
    key: str,
    *,
    existing: AbstractSet[str],
    etags: dict[str, str],
    replace: tuple[str, ...],
    immutable: Callable[[str], bool],
    tmp: Path,
    gzipped: dict[str, str],
) -> int:
    forced = key.startswith(replace or ("\0",))
    if key in existing and not forced and immutable(key):
        return 0
    # A forced key that exists is written again, since the function serves it before the alias.
    if (
        key.endswith(".csv.gz")
        and not (forced and key in existing)
        and _aliased(s3, bucket, p, key, existing=existing, etags=etags, gzipped=gzipped)
    ):
        print(f"alias {bucket}/{key} (served from {key[:-3]})")  # noqa: T201 - the deploy log
        return 0
    digest = None
    if key in existing and not forced:
        # A single-part upload's ETag is the MD5 of its bytes, so the listing settles most
        # mutable keys without a HEAD each; a multipart one is checked by its stored SHA-256.
        tag = etags[key]
        if len(tag) == MD5_HEX and "-" not in tag:
            if tag == _md5(p):
                return 0
        else:
            digest = _sha256(p)
            meta = s3.head_object(Bucket=bucket, Key=key).get("Metadata", {})
            if meta.get("sha256") == digest:
                return 0
    digest = digest or _sha256(p)
    ctype = TYPES.get(p.suffix) or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    size = p.stat().st_size
    if stored_gzipped(key, size):
        gz = tmp / "body.gz"
        gzip_to(p, gz)
        s3.upload_file(str(gz), bucket, key, ExtraArgs=dict(gzip_args(ctype, digest, size)))
        gzipped[key] = _sha256(gz)
        print(f"put {bucket}/{key} ({size} bytes, {gz.stat().st_size} gzipped)")  # noqa: T201 - the deploy log
        gz.unlink()
        return 1
    s3.upload_file(
        str(p), bucket, key, ExtraArgs={"ContentType": ctype, "Metadata": {"sha256": digest}}
    )
    print(f"put {bucket}/{key} ({size} bytes)")  # noqa: T201 - the deploy log
    return 1


def _aliased(  # noqa: PLR0913 - the options are keyword-only and named at each call
    s3: S3Client,
    bucket: str,
    p: Path,
    key: str,
    *,
    existing: AbstractSet[str],
    etags: dict[str, str],
    gzipped: dict[str, str],
) -> bool:
    """Whether the stored CSV beside a data.csv.gz is its bytes already.

    They are when this push gzipped it, or an earlier one that stopped before it finished.
    """
    csv = key[:-3]
    if csv in gzipped:
        return gzipped[csv] == _sha256(p)
    if csv not in existing:
        return False
    tag = etags.get(csv, "")
    if len(tag) != MD5_HEX or "-" in tag or tag != _md5(p):
        return False
    return is_gzip(s3.head_object(Bucket=bucket, Key=csv).get("ContentEncoding"))


def gzip_args(ctype: str, sha256: str, size: int) -> UploadArgs:
    return {
        "ContentType": ctype,
        "ContentEncoding": "gzip",
        "Metadata": {"sha256": sha256, "size": str(size)},
    }


def _built_to(p: Path, lay: Layout | None) -> bool:
    """Whether a local query copy follows lay, so the record written beside it is true."""
    if lay is None:
        return True

    return follows(pq.read_metadata(p), lay)


def _push_query(  # noqa: PLR0913 - the options are keyword-only and named at each call
    s3: S3Client, bucket: str, p: Path, key: str, lay: Layout, *, etags: dict[str, str]
) -> int:
    """Upload a query copy unless R2's follows lay.

    The record is written after the upload, so it never names a layout the copy in R2 does not
    follow.
    """
    if key in etags and (ok := _follows(s3, bucket, key, lay, etags)) is not False:
        if ok is None:
            _record(s3, bucket, key, lay)
        return 0
    s3.upload_file(
        str(p),
        bucket,
        key,
        ExtraArgs={"ContentType": TYPES[".parquet"], "Metadata": {"sha256": _sha256(p)}},
    )
    _record(s3, bucket, key, lay)
    print(f"put {bucket}/{key} ({p.stat().st_size} bytes)")  # noqa: T201 - the deploy log
    return 1


def check_expected(
    expect: Iterable[str], existing: set[str], replace: tuple[str, ...] = ()
) -> None:
    rebuilt = [k for k in expect if replace and k.startswith(replace)]
    if rebuilt:
        sys.exit(
            f"{len(rebuilt)} file(s) under --replace came from the build cache, e.g. {rebuilt[0]}; "
            "build without the cache to replace them"
        )
    # A data.csv.gz is not stored apart from the gzipped data.csv it is served from.
    missing = sorted(
        k for k in set(expect) - existing if not (k.endswith(".csv.gz") and k[:-3] in existing)
    )
    if missing:
        sys.exit(
            f"{len(missing)} file(s) the cached build left out are not in R2, e.g. "
            + ", ".join(missing[:5])
            + "; build without the cache so they are written again"
        )


def check_partitions(
    keys: Iterable[str], existing: set[str], replace: tuple[str, ...] = ()
) -> None:
    """Refuse a push that adds partition files to a version R2 holds the manifest of.

    That would add a file to a published version, which a change to `partition_by` does to every
    version it rebuilds. Only a replace may, so nothing is uploaded. A version is pushed in key
    order, so by/ goes up before its manifest and a push cut short is finished by the next one.
    """
    added = sorted(
        {
            m.group(1)
            for k in keys
            if k not in existing
            and (m := PARTITION.match(k))
            and f"{m.group(1)}manifest.json" in existing
            and not k.startswith(replace or ("\0",))
        }
    )
    if added:
        sys.exit(
            f"{len(added)} published version(s) would gain partition files outside a replace, "
            f"e.g. {added[0]}by/. A change to partition_by corrects published versions "
            "(docs/CORRECTIONS.md): run the Deploy workflow with replace set to " + " ".join(added)
        )


def pull_store(  # noqa: PLR0913 - the options are named at each call
    store: Path,
    bucket: str = RAW_BUCKET,
    only: tuple[str, ...] = (),
    skip: AbstractSet[tuple[str, str]] = frozenset(),
    *,
    newest: bool = False,
    withheld: Callable[[str, str], bool] = lambda _slug, _version: False,
) -> int:
    """Fetch every source file a committed manifest names and is missing locally.

    The versions in skip are left out, since the build takes them from its cache. Only the newest
    catalogue snapshot is needed to build, and of a rolling source's fetches that are no snapshot,
    only the newest, which latest/ serves. With newest, only each dataset's newest fetch is
    fetched.
    """
    s3 = client()
    n = 0
    paths = sorted(store.glob("*/*/manifest.json"))
    last = {p.parts[-3]: p for p in paths}
    old_catalogues = [p for p in paths if p.parts[-3] == CATALOGUE][:-1]
    for mp in (p for p in paths if p not in old_catalogues and (not only or p.parts[-3] in only)):
        if (mp.parts[-3], mp.parts[-2]) in skip or (newest and last[mp.parts[-3]] != mp):
            continue
        m = st.Manifest.read(mp)
        if not m.snapshot and last[mp.parts[-3]] != mp:
            continue
        want = [(st.source_path(store, m), m.sha256)]
        if m.history:
            want.append((st.history_path(store, m), m.history["sha256"]))
        for dest, sha in want:
            if dest.exists() and st.sha256_file(dest) == sha:
                continue
            key = f"{m.dataset}/{m.version}/{dest.name}"
            # history.parquet stays where it is; only the publisher's file has a second place.
            get = _download_withheld if withheld(m.dataset, m.version) else _download_checked
            try:
                key = get(s3, bucket, key, dest, sha)
            except Exception as e:
                if not newest:
                    raise
                dest.unlink(missing_ok=True)
                print(f"WARNING {m.dataset}: {key} not pulled ({e}); its fetch will be held back")  # noqa: T201 - the deploy log
                continue
            n += 1
            print(f"got {bucket}/{key}")  # noqa: T201 - the deploy log
    if not newest:
        slugs = sorted({p.parts[-3] for p in paths if not only or p.parts[-3] in only})
        n += _pull_reads(s3, bucket, store, [last[slug] for slug in slugs])
    return n


def _pull_reads(s3: S3Client, bucket: str, store: Path, newest: list[Path]) -> int:
    """Fetch each feed's newest read, given the newest manifest of each dataset.

    It sits beside the feed's folders and every fetch rewrites it, so it is always read again. A
    feed without one carries last_seen to its newest fetch alone.
    """
    n = 0
    for mp in newest:
        if not st.Manifest.read(mp).history:
            continue
        slug = mp.parts[-3]
        dest = st.read_path(store, slug)
        try:
            s3.download_file(bucket, f"{slug}/read.json", str(dest))
            n += 1
        except Exception:  # noqa: BLE001 - absent until the feed's first quiet read
            dest.unlink(missing_ok=True)
    return n


def _download_checked(s3: S3Client, bucket: str, key: str, dest: Path, sha256: str) -> str:
    """Fetch key to dest and check its bytes. Returns the key."""
    s3.download_file(bucket, key, str(dest))
    if st.sha256_file(dest) != sha256:
        msg = f"{dest}: sha256 does not match the manifest"
        raise ValueError(msg)
    return key


def is_source(key: str) -> bool:
    """Whether a raw store key is a publisher's file."""
    return key.rsplit("/", 1)[-1].startswith("source.")


def _download_withheld(s3: S3Client, bucket: str, key: str, dest: Path, sha256: str) -> str:
    """_download_checked for a withheld version: its publisher's file is under WITHHELD_PREFIX.

    The ordinary key is read while the file has not been moved.
    """
    from botocore.exceptions import ClientError  # noqa: PLC0415 - the deploy extra

    if not is_source(key):
        return _download_checked(s3, bucket, key, dest, sha256)
    try:
        return _download_checked(s3, bucket, WITHHELD_PREFIX + key, dest, sha256)
    except ClientError as e:
        if not _missing(e):
            raise
    return _download_checked(s3, bucket, key, dest, sha256)


def check_withheld(
    store: Path, withheld: Callable[[str, str], bool], bucket: str = RAW_BUCKET
) -> None:
    """Stop when a withheld version still has its publisher's file at the ordinary key.

    Every deployment of the site, however old, serves that key once the version's manifest is
    published, whatever the register says today.
    """
    s3 = client()
    versions = [
        (p.parts[-3], p.parts[-2])
        for p in sorted(store.glob("*/*/manifest.json"))
        if withheld(p.parts[-3], p.parts[-2])
    ]
    found = sorted(
        k for slug, version in versions for k in _etags(s3, bucket, f"{slug}/{version}/source.")
    )
    if found:
        sys.exit(
            f"{len(found)} publisher's file(s) withheld by the register are still at a key the site "
            f"serves, e.g. {', '.join(found[:5])}; nothing was uploaded. Run `publicdata store "
            "withhold-move`, check what it lists, then run it with --apply"
        )


def withhold_move(
    store: Path,
    slugs: Iterable[str],
    withheld: Callable[[str, str], bool],
    *,
    apply: bool = False,
    bucket: str = RAW_BUCKET,
) -> int:
    """Move each withheld publisher's file in the raw store under WITHHELD_PREFIX.

    A key is deleted only once the copy's bytes match the SHA-256 in the version's manifest: the
    committed one, or for a fetch that is not merged yet, the one the raw store holds beside it.
    Without apply it only lists. Returns how many could not be moved.
    """
    s3 = client()
    todo = [
        (key, size)
        for slug in sorted(slugs)
        for key, (size, _) in sorted(_listing(s3, bucket, f"{slug}/").items())
        if key.count("/") == RAW_DEPTH and is_source(key) and withheld(slug, key.split("/")[1])
    ]
    failed = 0
    for key, size in todo:
        dest = WITHHELD_PREFIX + key
        if not apply:
            print(f"would move {bucket}/{key} to {dest} ({size} bytes)")  # noqa: T201 - the run's log
            continue
        try:
            slug, version, _ = key.split("/")
            want = _manifest_sha256(s3, bucket, store, slug, version)
            if not _holds(s3, bucket, dest, want):
                s3.copy_object(Bucket=bucket, Key=dest, CopySource={"Bucket": bucket, "Key": key})
            if not _holds(s3, bucket, dest, want):
                failed += 1
                why = "the copy does not match the manifest's sha256"
                print(f"withhold-move: {key} kept, {why}", file=sys.stderr)  # noqa: T201 - the run's log
                continue
            s3.delete_object(Bucket=bucket, Key=key)
        except Exception as e:  # noqa: BLE001 - one bad object must not stop the rest
            failed += 1
            print(f"withhold-move: {key} kept, {e}", file=sys.stderr)  # noqa: T201 - the run's log
            continue
        print(f"moved {bucket}/{key} to {dest} ({size} bytes)")  # noqa: T201 - the run's log
    done = len(todo) - failed
    print(f"withhold-move: {done} file(s) {'moved' if apply else 'to move'}, {failed} failed")  # noqa: T201 - the run's log
    return failed


def _manifest_sha256(s3: S3Client, bucket: str, store: Path, slug: str, version: str) -> str:
    local = st.version_dir(store, slug, version) / "manifest.json"
    if local.exists():
        return st.Manifest.read(local).sha256
    body = s3.get_object(Bucket=bucket, Key=f"{slug}/{version}/manifest.json")["Body"].read()
    return str(json.loads(body)["sha256"])


def _holds(s3: S3Client, bucket: str, key: str, sha256: str) -> bool:
    """Whether the object at key, read in full, has these bytes. A missing one does not."""
    from botocore.exceptions import ClientError  # noqa: PLC0415 - the deploy extra

    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "object"
        try:
            s3.download_file(bucket, key, str(dest))
        except ClientError as e:
            if not _missing(e):
                raise
            return False
        return st.sha256_file(dest) == sha256


def downloader(bucket: str) -> Callable[[str, Path], bool]:
    """download(key, path) for a bucket, False when the key is not there.

    One client serves every thread.
    """
    from botocore.exceptions import ClientError  # noqa: PLC0415 - the deploy extra

    s3 = client()

    def download(key: str, dest: Path) -> bool:
        try:
            s3.download_file(bucket, key, str(dest))
        except ClientError as e:
            dest.unlink(missing_ok=True)
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey"):
                return False
            raise
        decode_stored(s3, bucket, key, dest)
        return True

    return download


def decode_stored(s3: S3Client, bucket: str, key: str, dest: Path) -> None:
    """Turn a downloaded object stored gzipped back into the file it was.

    It is checked against the SHA-256 stored with it. Only bytes that open like gzip cost a HEAD.
    """
    with dest.open("rb") as f:
        if f.read(2) != GZIP_MAGIC:
            return
    head = s3.head_object(Bucket=bucket, Key=key)
    if not is_gzip(head.get("ContentEncoding")):
        return
    plain = dest.with_name(dest.name + ".plain")
    gunzip_to(dest, plain)
    want = head.get("Metadata", {}).get("sha256")
    if want and _sha256(plain) != want:
        plain.unlink()
        dest.unlink()
        sys.exit(f"{bucket}/{key} does not decode to the SHA-256 stored with it")
    plain.replace(dest)


# Apart from the raw store, so the fetch runner's credential cannot plant an entry a deploy reuses.
CACHE_BUCKET = "publicdata-build-cache"
# When each entry the last pruning push found unused was first found so; it is deleted only once
# it has stayed unused this long, so a preview that listed it beforehand still finds it whole.
UNUSED = ".unused.json"
GRACE_HOURS = 24
WORKERS = 16


def _missing(e: ClientError) -> bool:
    return e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey")


# A cache key (BuildCache.key), or a social card's; any other object in the bucket is left alone.
ENTRY = re.compile(r"(card-)?[0-9a-f]{64}")


def _entry(key: str) -> str:
    return key.split("/", 1)[0]


def _cached(key: str) -> bool:
    parts = key.split("/")
    return (
        len(parts) > 1 and bool(ENTRY.fullmatch(parts[0])) and ".." not in parts and "" not in parts
    )


def cache_pull(
    root: Path,
    *,
    meta_only: bool = False,
    entries: set[str] | None = None,
    bucket: str = CACHE_BUCKET,
) -> int:
    """Copy the build cache down from R2 into root, each entry's meta.json last.

    An entry whose files did not all arrive is never taken for whole, and an entry deleted while
    it was copied is left out. With meta_only, the records alone are copied, which is all a plan
    needs. With entries, only those are copied.
    """
    from botocore.exceptions import ClientError  # noqa: PLC0415 - the deploy extra

    s3 = client()
    keys = [k for k in _etags(s3, bucket, "") if _cached(k)]
    if entries is not None:
        keys = [k for k in keys if _entry(k) in entries]
    if meta_only:
        keys = [k for k in keys if k.endswith("/meta.json")]
    files = [k for k in keys if not k.endswith("/meta.json")]
    metas = [k for k in keys if k.endswith("/meta.json")]
    gone: set[str] = set()

    def get(key: str) -> bool:
        entry = _entry(key)
        if entry in gone:
            return False
        dest = root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            s3.download_file(bucket, key, str(dest))
        except ClientError as e:
            if not _missing(e):
                raise
            gone.add(entry)
            dest.unlink(missing_ok=True)
            return False
        return True

    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(get, files))
        return sum(pool.map(get, [k for k in metas if _entry(k) not in gone]))


def _delete(s3: S3Client, bucket: str, keys: list[str]) -> None:
    for i in range(0, len(keys), 1000):
        r = s3.delete_objects(
            Bucket=bucket,
            Delete={"Objects": [{"Key": k} for k in keys[i : i + 1000]], "Quiet": True},
        )
        if r.get("Errors"):
            e = r["Errors"]
            sys.exit(
                f"cache push: {len(e)} key(s) were not deleted, e.g. "
                + ", ".join(f"{x.get('Key')} ({x.get('Code')})" for x in e[:5])
            )


def _unused(s3: S3Client, bucket: str) -> dict[str, str]:
    from botocore.exceptions import ClientError  # noqa: PLC0415 - the deploy extra

    try:
        body = s3.get_object(Bucket=bucket, Key=UNUSED)["Body"].read()
    except ClientError as e:
        if _missing(e):
            return {}
        raise
    unused: dict[str, str] = json.loads(body)
    return unused


def cache_push(
    root: Path,
    *,
    prune: bool = False,
    now: datetime | None = None,
    bucket: str = CACHE_BUCKET,
) -> tuple[int, int]:
    """Upload the entries under root that R2 lacks or holds in another form.

    Files go before each meta.json. With prune, R2's entries that root no longer holds are noted
    as unused, and those a push noted GRACE_HOURS or more ago are deleted, meta.json first; so run
    it only from a build that pruned root to the entries the store can use. Returns (uploaded,
    deleted).
    """
    s3 = client()
    remote = {k: v for k, v in _etags(s3, bucket, "").items() if _cached(k)}
    local = {
        p.relative_to(root).as_posix(): p
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.relative_to(root).parts[0].startswith(".")
    }

    def changed(key: str) -> bool:
        tag = remote.get(key)
        if tag is None:
            return True
        if len(tag) == MD5_HEX and "-" not in tag:
            return tag != _md5(local[key])
        meta = s3.head_object(Bucket=bucket, Key=key).get("Metadata", {})
        return meta.get("sha256") != _sha256(local[key])

    def put(key: str) -> None:
        p = local[key]
        ctype = TYPES.get(p.suffix) or "application/octet-stream"
        s3.upload_file(
            str(p),
            bucket,
            key,
            ExtraArgs={"ContentType": ctype, "Metadata": {"sha256": _sha256(p)}},
        )

    with ThreadPoolExecutor(WORKERS) as pool:
        todo = [k for k, c in zip(local, pool.map(changed, local), strict=True) if c]
        list(pool.map(put, [k for k in todo if not k.endswith("/meta.json")]))
        list(pool.map(put, [k for k in todo if k.endswith("/meta.json")]))
    if not prune:
        return len(todo), 0
    now = now or datetime.now(UTC)
    held = {_entry(k) for k in local}
    seen = _unused(s3, bucket)
    unused = {e: seen.get(e, now.isoformat()) for e in sorted({_entry(k) for k in remote} - held)}
    due = {
        e
        for e, t in unused.items()
        if now - datetime.fromisoformat(t) >= timedelta(hours=GRACE_HOURS)
    }
    gone = sorted(k for k in remote if _entry(k) in due)
    # Without its meta.json an entry is a miss, so one that is half deleted is never read as whole.
    _delete(s3, bucket, [k for k in gone if k.endswith("/meta.json")])
    _delete(s3, bucket, [k for k in gone if not k.endswith("/meta.json")])
    s3.put_object(
        Bucket=bucket,
        Key=UNUSED,
        Body=json.dumps({e: t for e, t in unused.items() if e not in due}, indent=0).encode(),
        ContentType="application/json",
    )
    return len(todo), len(due)


def source_keys(root: Path) -> dict[str, str]:
    """The raw store key of each publisher's file the versions under root list.

    Each is keyed by the URL path the /d/ function serves it at.
    """
    out = {}
    for man in sorted(root.glob("d/*/v/*/manifest.json")):
        m = json.loads(man.read_text(encoding="utf-8"))
        if m.get("source_withheld"):
            continue
        slug, version = man.parts[-4], man.parts[-2]
        ext = st.ext_of(m.get("filename", ""))
        out[f"d/{slug}/v/{version}/source.{ext}"] = f"{slug}/{version}/source.{ext}"
    return out


def check_sources(roots: list[Path], bucket: str = RAW_BUCKET) -> int:
    """Check every version under the roots has its publisher's file in the raw store.

    The raw store is where the site serves the file from. Returns how many were checked.
    """
    s3 = client()
    want: dict[str, str] = {}
    for r in roots:
        want |= source_keys(r)

    slugs = sorted({v.split("/")[0] + "/" for v in want.values()})
    with ThreadPoolExecutor(WORKERS) as pool:
        have = {k for got in pool.map(lambda sc: _etags(s3, bucket, sc), slugs) for k in got}
    missing = sorted(k for k, v in want.items() if v not in have)
    if missing:
        sys.exit(
            f"{len(missing)} version(s) list a publisher's file the raw store does not hold, e.g. "
            + ", ".join(missing[:5])
        )
    return len(want)


def _listing(s3: S3Client, bucket: str, prefix: str) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        out.update(
            (o["Key"], (o.get("Size", 0), o.get("ETag", "").strip('"')))
            for o in page.get("Contents", [])
        )
    return out


# The largest object one PUT writes, which is what a conditional write needs.
PUT_MAX = 5 * 1024**3 - 1


def restore_gzip(  # noqa: C901, PLR0913, PLR0915 - one pass, its checks in order; keyword options
    *,
    bucket: str = "publicdata-dist",
    prefix: str = "d/",
    apply: bool = False,
    workers: int = 4,
    dedupe_csv_gz: bool = False,
    kept: Path | None = None,
) -> dict[str, int]:
    """Store the dated text files that went up before gzip at rest gzipped, in place.

    Each object's bytes are checked against the hash it was stored with before it is rewritten
    at the same key, and read back and checked again after; an object that fails the second check
    is put back as it was. Both writes are conditional on the ETag the run last saw, so a deploy
    that writes the key meanwhile is never undone. An object already marked gzip is skipped, so a
    run that stops can be run again. Without apply it counts from the listing alone. With
    dedupe_csv_gz, a version's separate data.csv.gz is deleted once its bytes are those of the
    gzipped data.csv beside it. Returns the totals it printed.
    """
    s3 = client()
    listing = _listing(s3, bucket, prefix)
    candidates = {k for k, (n, _) in listing.items() if stored_gzipped(k, n)}
    if apply and dedupe_csv_gz:
        # A CSV gzipped earlier can be listed below the size that makes it a candidate.
        candidates |= {k for k in listing if k + ".gz" in listing and stored_gzipped(k, GZIP_MIN)}
    todo = sorted(candidates)
    totals = {"objects": len(todo), "done": 0, "already": 0, "failed": 0, "before": 0}
    totals |= {"after": 0, "skipped": 0, "deduped": 0, "deduped_bytes": 0}
    if not apply:
        return _restore_dry_run(todo, listing, totals)
    tmp = Path(tempfile.mkdtemp(prefix="restore-gzip-"))
    kept_dir = kept or Path.cwd() / "restore-gzip-kept"

    def one(key: str) -> tuple[str, int, int, int]:
        size = listing[key][0]
        work = Path(tempfile.mkdtemp(dir=tmp))
        try:
            head = s3.head_object(Bucket=bucket, Key=key)
            restored: Restored
            if is_gzip(head.get("ContentEncoding")):
                restored = ("already", size, size, head.get("ETag"), None)
            elif size < GZIP_MIN:
                return "skipped", size, size, 0
            else:
                restored = _restore_one(s3, bucket, key, head=head, work=work, kept=kept_dir)
            state, before, after, etag, gz_sha = restored
            freed = 0
            if dedupe_csv_gz and key.endswith(".csv"):
                freed = _dedupe_csv_gz(s3, bucket, key, listing, etag=etag, gz_sha=gz_sha)
        except Exception as e:  # noqa: BLE001 - one bad object must not stop the run
            print(f"restore: {key} FAILED {e}", file=sys.stderr)  # noqa: T201 - the run's log
            return "failed", size, size, 0
        else:
            return state, before, after, freed
        finally:
            shutil.rmtree(work, ignore_errors=True)

    by_ext: dict[str, list[int]] = {}
    try:
        with ThreadPoolExecutor(workers) as pool:
            for key, (state, before, after, freed) in zip(todo, pool.map(one, todo), strict=True):
                totals[state] += 1
                if freed:
                    totals["deduped"] += 1
                    totals["deduped_bytes"] += freed
                    print(f"delete {bucket}/{key}.gz: served from {key} ({freed} bytes)")  # noqa: T201 - the run's log
                if state != "done":
                    continue
                print(f"gzip {bucket}/{key}: {before} -> {after} bytes")  # noqa: T201 - the run's log
                totals["before"] += before
                totals["after"] += after
                e = by_ext.setdefault(key.rsplit(".", 1)[-1], [0, 0, 0])
                e[0] += 1
                e[1] += before
                e[2] += after
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for ext, (n, before, after) in sorted(by_ext.items()):
        print(f"restore: .{ext} {n} object(s), {before} -> {after} bytes, {before - after} saved")  # noqa: T201 - the run's log
    totals["saved"] = totals["before"] - totals["after"] + totals["deduped_bytes"]
    deleted = f" with {totals['deduped']} data.csv.gz deleted" if totals["deduped"] else ""
    print(  # noqa: T201 - the run's log
        f"restore: {totals['done']} object(s) gzipped, {totals['saved']} bytes saved{deleted}; "
        f"{totals['already']} were already, {totals['failed']} failed"
    )
    return totals


def _restore_dry_run(
    todo: list[str], listing: dict[str, tuple[int, str]], totals: dict[str, int]
) -> dict[str, int]:
    by_ext: dict[str, list[int]] = {}
    for k in todo:
        e = by_ext.setdefault(k.rsplit(".", 1)[-1], [0, 0])
        e[0] += 1
        e[1] += listing[k][0]
        totals["before"] += listing[k][0]
    for ext, (n, size) in sorted(by_ext.items()):
        print(f"restore: .{ext} {n} object(s), {size} bytes")  # noqa: T201 - the run's log
    print(  # noqa: T201 - the run's log
        f"restore: dry run, {len(todo)} object(s) of {totals['before']} bytes listed; one "
        "already gzipped counts at its stored size. Pass --apply to rewrite them."
    )
    totals["saved"] = 0
    return totals


def _single_md5(tag: str | None) -> str | None:
    tag = (tag or "").strip('"')
    return tag if len(tag) == MD5_HEX and "-" not in tag else None


def _dedupe_csv_gz(  # noqa: PLR0913 - the options are keyword-only and named at each call
    s3: S3Client,
    bucket: str,
    key: str,
    listing: dict[str, tuple[int, str]],
    *,
    etag: str | None,
    gz_sha: str | None,
) -> int:
    """Deletes key.gz when it holds the bytes now stored at key, so the function's alias serves it.

    Returns the bytes freed.
    """
    gz_key = key + ".gz"
    if gz_key not in listing:
        return 0
    size, gz_tag = listing[gz_key]
    same = _single_md5(etag) is not None and _single_md5(etag) == _single_md5(gz_tag)
    if not same and gz_sha:
        same = s3.head_object(Bucket=bucket, Key=gz_key).get("Metadata", {}).get("sha256") == gz_sha
    if not same:
        return 0
    s3.delete_object(Bucket=bucket, Key=gz_key)
    return size


def _put(  # noqa: PLR0913 - the options are keyword-only and named at each call
    s3: S3Client, bucket: str, key: str, body: Path, *, if_match: str, args: UploadArgs
) -> str:
    if body.stat().st_size > PUT_MAX:
        msg = f"{body.stat().st_size} bytes is over what one conditional PUT writes"
        raise ValueError(msg)
    with body.open("rb") as f:
        r = s3.put_object(Bucket=bucket, Key=key, Body=f, IfMatch=if_match, **args)
    return r["ETag"]


def _restore_one(  # noqa: PLR0913 - the options are keyword-only and named at each call
    s3: S3Client,
    bucket: str,
    key: str,
    *,
    head: HeadObjectOutputTypeDef,
    work: Path,
    kept: Path,
) -> Restored:
    plain, gz = work / "plain", work / "body.gz"
    s3.download_file(bucket, key, str(plain))
    digest, size = _sha256(plain), plain.stat().st_size
    want = head.get("Metadata", {}).get("sha256")
    tag = _single_md5(head.get("ETag"))
    if want and want != digest:
        msg = f"read back as {digest}, stored with {want}"
        raise ValueError(msg)
    if not want and tag and tag != _md5(plain):
        msg = "read back with an MD5 that is not its ETag"
        raise ValueError(msg)
    if size != head.get("ContentLength", size):
        msg = f"read back {size} bytes of {head['ContentLength']}"
        raise ValueError(msg)
    gzip_to(plain, gz)
    gunzip_to(gz, work / "check")
    if _sha256(work / "check") != digest:
        msg = "does not survive gzip"
        raise ValueError(msg)
    ctype = head.get("ContentType") or TYPES.get(Path(key).suffix) or "application/octet-stream"
    args = gzip_args(ctype, digest, size)
    args["Metadata"] = {**head.get("Metadata", {}), **args["Metadata"]}
    etag = _put(s3, bucket, key, gz, if_match=head["ETag"], args=args)
    try:
        _check_rewrite(s3, bucket, key, work, digest)
    except Exception as e:
        original: UploadArgs = {"ContentType": ctype, "Metadata": head.get("Metadata", {})}
        try:
            _put(s3, bucket, key, plain, if_match=etag, args=original)
        except Exception as again:  # noqa: BLE001 - whatever stops it, the original is kept
            dest = kept / key
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(plain), dest)
            msg = f"{e}, and was not put back ({again}); the original is at {dest}"
            raise ValueError(msg) from e
        raise
    return "done", size, gz.stat().st_size, etag, _sha256(gz)


def _check_rewrite(s3: S3Client, bucket: str, key: str, work: Path, digest: str) -> None:
    """Read a rewritten object back and check it decodes to the bytes it was."""
    back, check = work / "back.gz", work / "check"
    s3.download_file(bucket, key, str(back))
    if not is_gzip(s3.head_object(Bucket=bucket, Key=key).get("ContentEncoding")):
        msg = "is not marked gzip after the rewrite"
        raise ValueError(msg)
    with back.open("rb") as f:
        magic = f.read(2)
    if magic == GZIP_MAGIC:
        gunzip_to(back, check)
    else:
        back.replace(check)
    if _sha256(check) != digest:
        msg = "does not decode to its bytes after the rewrite"
        raise ValueError(msg)


def shared_report(  # noqa: C901 - one pass over the listing, grouped and joined in order
    *, bucket: str = "publicdata-dist", prefix: str = "d/", workers: int = 8
) -> SharedReport:
    """What storing each distinct dated file once would save, by extension.

    It is read without changing the bucket. Objects are grouped by stored size, and two in a group
    are the same when their ETags match, which compares the stored bytes, or the SHA-256 in their
    metadata does, which since #51 is of the decoded bytes for a gzipped object. Sameness is
    transitive, so a file matching one copy by ETag and another by SHA-256 joins both. A
    single-part ETag is an MD5, so two that differ settle it; a HEAD is sent only in a group
    holding a multipart ETag, whose value depends on how the file was uploaded. A HEADed file
    without a SHA-256 can match only on its ETag and is counted as `unhashed`. A key deleted while
    the report runs is left out. `across` is what storing each file once would save beyond storing
    it once per dataset.
    """
    from botocore.exceptions import ClientError  # noqa: PLC0415 - the deploy extra

    s3 = client()
    listing = {k: v for k, v in _listing(s3, bucket, prefix).items() if dated_file(k) and v[0]}
    by_size: dict[int, list[str]] = defaultdict(list)
    for k, (n, _) in listing.items():
        by_size[n].append(k)
    groups = [ks for ks in by_size.values() if len(ks) > 1]
    ask = [
        k
        for ks in groups
        if len({listing[k][1] for k in ks}) > 1 and any(not _single_md5(listing[k][1]) for k in ks)
        for k in ks
    ]

    def sha(k: str) -> str | None:
        try:
            return s3.head_object(Bucket=bucket, Key=k).get("Metadata", {}).get("sha256", "")
        except ClientError as e:
            if _missing(e):
                return None
            raise

    with ThreadPoolExecutor(workers) as pool:
        shas = dict(zip(ask, pool.map(sha, ask), strict=True))
    gone = {k for k, v in shas.items() if v is None}

    totals: SharedReport = {
        "objects": len(listing) - len(gone),
        "heads": len(ask),
        "gone": len(gone),
        "unhashed": sum(1 for v in shas.values() if v == ""),
        "bytes": sum(n for k, (n, _) in listing.items() if k not in gone),
        "copies": 0,
        "saved": 0,
        "across": 0,
        "by_ext": {},
    }
    parent = {k: k for ks in groups for k in ks}

    def root(k: str) -> str:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for group in groups:
        ks = sorted(k for k in group if k not in gone)
        owner: dict[str, str] = {}
        for k in ks:
            for i in (f"etag:{listing[k][1]}", *([f"sha256:{shas[k]}"] if shas.get(k) else [])):
                a, b = root(owner.setdefault(i, k)), root(k)
                parent[max(a, b)] = min(a, b)
        comps: dict[str, set[str]] = {}
        for k in ks:
            seen = root(k)
            comps.setdefault(seen, set()).add(k.split("/")[1])
            if seen == k:
                continue
            name = k.rsplit("/", 1)[-1]
            ext = "csv.gz" if name.endswith(".csv.gz") else Path(name).suffix[1:]
            e = totals["by_ext"].setdefault(ext, [0, 0])
            e[0] += 1
            e[1] += listing[k][0]
            totals["copies"] += 1
            totals["saved"] += listing[k][0]
        if ks:
            totals["across"] += listing[ks[0]][0] * sum(len(d) - 1 for d in comps.values())
    return totals
