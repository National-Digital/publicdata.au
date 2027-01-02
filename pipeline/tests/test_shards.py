import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

from publicdata import shards
from publicdata.__main__ import main
from publicdata.register import load

if TYPE_CHECKING:
    from collections.abc import Iterable

DEPLOY = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "deploy.yml"


def test_small_changes_build_in_one_job() -> None:
    assert shards.plan({"a": 30, "b": 20, "c": 0}, 4, floor=100) == [["a", "b"]]
    assert shards.plan({"a": 0}, 4) == []


def test_large_changes_spread_and_a_dataset_larger_than_a_share_builds_alone() -> None:
    w = {"gnaf": 1850, "eucalypts": 580, "water": 360, "tas": 240, "qld": 210, "abs": 100}
    jobs = shards.plan(w, 4, floor=0)
    assert ["gnaf"] in jobs
    assert sorted(s for j in jobs for s in j) == sorted(w)
    assert len(jobs) <= 4


def test_more_jobs_than_allowed_fall_back_to_the_lightest_job() -> None:
    w = {"a": 7, "b": 7, "c": 7, "d": 3, "e": 3, "f": 3}
    # Two jobs of 15 cannot hold them (7+7, 7+3+3, 3), so each goes to the lighter job.
    jobs = shards.plan(w, 2, floor=0)
    assert len(jobs) == 2
    assert sorted(s for j in jobs for s in j) == sorted(w)
    assert sorted(sum(w[s] for s in j) for j in jobs) == [14, 16]


def _build(
    store: Path,
    out: Path,
    cache: Path,
    *slugs: str,
    built: Iterable[Path] = (),
    published: Path | None = None,
) -> list[str]:
    args = ["build", *slugs, *(["--no-site"] if slugs else []), "--store", str(store)]
    args += ["--out", str(out)]
    if published:
        args += ["--published", str(published)]
    args += ["--cache", str(cache), "--absent", str(out) + ".absent.json"]
    for b in built:
        args += ["--built", str(b)]
    assert main(args) == 0
    absent: list[str] = json.loads((out.parent / (out.name + ".absent.json")).read_text())
    return absent


def test_shards_fill_the_cache_the_deploy_builds_from(
    fixture_store: Path, tmp_path: Path, register_dir: Path
) -> None:
    every = [d.slug for d in load(register_dir) if d.publishable]
    assert sorted(shards.weights(load(register_dir), fixture_store, tmp_path / "none")) == sorted(
        d.slug for d in load(register_dir)
    )
    # A database alone in a shard, as G-NAF is.
    one, two = ["gnaf"], [s for s in every if s != "gnaf"]
    for name, slugs in (("a", one), ("b", two)):
        _build(fixture_store, tmp_path / name, tmp_path / f"c{name}", *slugs)
        absent = str(tmp_path / f"{name}.absent.json")
        assert main(["gate", str(tmp_path / name), "--absent", absent, "--versions-only"]) == 0
    cache = tmp_path / "cache"
    shutil.copytree(tmp_path / "ca", cache)
    shutil.copytree(tmp_path / "cb", cache, dirs_exist_ok=True)
    w = shards.weights(load(register_dir), fixture_store, cache)
    assert not any(w.values())
    # Without the shard trees the deploy leaves their files out, reading back from R2 only the
    # SQLite its pages draw from; with them a preview has them all.
    r2 = tmp_path / "r2"
    shutil.copytree(tmp_path / "a", r2)
    shutil.copytree(tmp_path / "b", r2, dirs_exist_ok=True)
    assert _build(fixture_store, tmp_path / "o1", cache, published=r2)
    assert (
        _build(fixture_store, tmp_path / "o2", cache, built=(tmp_path / "a", tmp_path / "b")) == []
    )
    assert main(["gate", str(tmp_path / "o2")]) == 0


def test_a_version_whose_writer_changed_is_still_to_build(
    fixture_store: Path, tmp_path: Path, register_dir: Path
) -> None:
    cache = tmp_path / "cache"
    _build(fixture_store, tmp_path / "o", cache)
    metas = [p for p in cache.glob("*/meta.json") if "writers" in json.loads(p.read_text())]
    meta = next(p for p in metas if json.loads(p.read_text())["writers"])
    m = json.loads(meta.read_text())
    m["writers"] = dict.fromkeys(m["writers"], "old")
    meta.chmod(0o644)
    meta.write_text(json.dumps(m))
    w = shards.weights(load(register_dir), fixture_store, cache)
    assert sum(1 for v in w.values() if v) == 1


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _pack_script() -> str:
    jobs = yaml.safe_load(DEPLOY.read_text(encoding="utf-8"))["jobs"]
    return next(str(s["run"]) for s in jobs["shard"]["steps"] if s.get("name") == "Pack the build")


@pytest.mark.skipif(not (shutil.which("zstd") and shutil.which("bash")), reason="needs zstd")
def test_a_preview_builds_the_same_site_from_what_a_shard_hands_over(
    fixture_store: Path, tmp_path: Path, register_dir: Path
) -> None:
    every = [d.slug for d in load(register_dir) if d.publishable]
    shard, large, cache = tmp_path / "shard", tmp_path / "large", tmp_path / "cache"
    (tmp_path / "start").touch()
    _build(fixture_store, shard, cache, *every)
    # A 4 KiB limit stands in for the Pages one; it also flags unrouted files, which stay put.
    main(["split", "--out", str(shard), "--large", str(large), "--limit-mib", str(4 / 1024)])
    moved = set(_files(large))
    script = _pack_script().replace("/mnt/work/shard", str(tmp_path / "pack"))
    env = {
        **os.environ,
        "DIST": str(shard),
        "DIST_LARGE": str(large),
        "BUILD_CACHE": str(cache),
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "JOB_INDEX": "0",
        "SLUGS": " ".join(every),
    }
    bash, tar = str(shutil.which("bash")), str(shutil.which("tar"))
    run = [bash, "-eo", "pipefail", "-c", script]
    subprocess.run(run, cwd=tmp_path, env=env, check=True)  # noqa: S603 - the workflow's own step
    handed = tmp_path / "handed"
    handed.mkdir()
    archive = str(tmp_path / "pack" / "built.tar.zst")
    unpack = [tar, "-C", str(handed), "-I", "zstd", "-xf", archive]
    subprocess.run(unpack, check=True)  # noqa: S603 - the test's own archive

    # The version files over the limit that a shard used to hand over and no longer does.
    unpacked = ("manifest.json", "schema.json", "schema.sql")
    left = {
        r
        for r in moved
        if r.startswith("d/")
        and "/v/" in r
        and not r.endswith(".parquet")
        and not (name := r.rsplit("/", 1)[1]).startswith("index.")
        and name not in unpacked
    }
    assert any(r.endswith(".parquet") for r in moved)
    assert left
    assert not left & set(_files(handed))

    everything = tmp_path / "everything"
    shutil.copytree(handed, everything)
    for rel in left:
        (everything / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(large / rel, everything / rel)
    was = _build(fixture_store, tmp_path / "before", cache, built=(everything,))
    absent = _build(fixture_store, tmp_path / "after", cache, built=(handed,))
    before, after = _files(tmp_path / "before"), _files(tmp_path / "after")
    # Only the files left behind differ, so what Pages is sent is the same.
    assert set(before) - set(after) == left
    assert [r for r in after if after[r] != before[r]] == []
    assert set(absent) - set(was) == left
    assert (
        main(["gate", str(tmp_path / "after"), "--absent", str(tmp_path / "after.absent.json")])
        == 0
    )
