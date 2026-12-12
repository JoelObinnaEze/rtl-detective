"""Run and replay the pinned Rasterion framebuffer read-path diagnosis."""

from __future__ import annotations

import argparse
import json
import shutil
from difflib import unified_diff
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from .hdl import run_hdl
from .regression import REVISION, SNAPSHOT, SOURCE_HASH, digest, write_json

FILE_LIST = "sim/framebuffer_read_path.f"
UPSTREAM_BENCH = "sim/tb_framebuffer_read_path.sv"
ADAPTER = "rtl/memory/sdram_pixel_adapter.sv"
TOP = "tb_framebuffer_read_path"
BENCH = SNAPSHOT.parents[1] / "subsystem" / f"{TOP}.sv"
PINNED = {
    "rtl/common/sync_fifo.sv": "c1dafbbd6cd47deb8fee3315ef77d714cff6a725b8cc351ea6783b2120f80f63",
    "rtl/memory/framebuffer_read_prefetch.sv": "5f530ccaffa6b077dc38022170c283b813104439e2ceff3e3343aa975dc11113",
    "rtl/memory/framebuffer_write_queue.sv": "589ea56dfc1c1d1b058b29a70b15be47e239fd49c9a827957386bc79f9dea015",
    "rtl/memory/framebuffer_arbiter.sv": SOURCE_HASH,
    ADAPTER: "088bb16b4620c4d4af14d4f21736ce2e8d88efeaad6e038ca0b98be9d36a567f",
    FILE_LIST: "4fc6cf886a14471617adbca6db5d63d60ada7357b87c42b6ea1465990de01cde",
    UPSTREAM_BENCH: "ad8d31cdf1736cfe8fbc9b4e355f47b75742db6cc9a2ce68b31e1e65f26b1e12",
}
ORIGINAL = b"controller_address <= request_pixel_address[21:1];"
MUTATION = b"""controller_address <= request_pixel_address[21:1] +
                                              (request_operation == OP_READ ? 21'd1 : 21'd0);"""
COUNTERS = ("fifo_words", "write_commits", "stalled_cycles", "refresh_accepted", "refresh_contention",
            "low_water_contention")


def source_files(mutated: bool, upstream: bool = False) -> dict[str, bytes]:
    files = {name: (SNAPSHOT / name).read_bytes() for name in PINNED}
    if {name: digest(data) for name, data in files.items()} != PINNED:
        raise ValueError("a Rasterion subsystem input differs from its pinned source")
    if not upstream:
        files[UPSTREAM_BENCH] = BENCH.read_bytes()
    if mutated:
        if files[ADAPTER].count(ORIGINAL) != 1:
            raise ValueError("ambiguous test-only address mutation")
        files[ADAPTER] = files[ADAPTER].replace(ORIGINAL, MUTATION, 1)
    return files


def stimulus(seed: int) -> dict[str, int]:
    random = Random(seed)
    values = {f"read_delay{i}": random.randint(1, 3) for i in range(2)}
    values.update({f"beat_delay{i}": random.randint(0, 2) for i in range(2)})
    values.update({f"write_delay{i}": random.randint(1, 3) for i in range(3)})
    values.update({f"renderer_gap{i}": random.randint(0, 1) for i in range(3)})
    return values


def analyze(stdout: str) -> dict[str, object]:
    expected = {
        "prefetch_accepted": [(100, 1), (104, 1)],
        "arbiter_read": [(0, 100, 1, 0), (0, 104, 1, 0)],
        "controller_read": [(50, 1, 0), (52, 1, 0)],
        "adapter_response": [((0xA001 + 2 * i) << 16 | (0xA000 + 2 * i),) for i in range(4)],
        "pixel_fifo_word": [(i, (0xA001 + 2 * i) << 16 | (0xA000 + 2 * i)) for i in range(4)],
    }
    events, mismatches, counts, coverage = [], [], {}, {}
    for line in stdout.splitlines():
        fields = line.split()
        if fields and fields[0] == "END":
            coverage = dict(zip(COUNTERS, map(int, fields[1:]), strict=True))
        if not fields or fields[0] != "TRACE":
            continue
        _, raw_cycle, boundary, *values = fields
        cycle, observed = int(raw_cycle), tuple(map(int, values))
        event = {"cycle": cycle, "boundary": boundary, "observed": observed}
        events.append(event)
        if boundary == "arbiter_output" and observed[0] == 0:
            boundary = "arbiter_read"
        if boundary in expected:
            index = counts.get(boundary, 0)
            wanted = expected[boundary][index] if index < len(expected[boundary]) else None
            event["expected"] = wanted
            counts[boundary] = index + 1
            if wanted != observed:
                mismatches.append(event)
    complete = bool(coverage) and all(counts.get(boundary) == len(items) for boundary, items in expected.items())
    return {"events": events, "mismatches": mismatches, "coverage": coverage, "complete": complete,
            "first_mismatch": next(iter(mismatches), None),
            "visible_symptom": next((item for item in mismatches if item["boundary"] == "pixel_fifo_word"), None)}


def execute(files: dict[str, bytes], plan: dict[str, int], directory: Path, upstream: bool = False) -> dict[str, object]:
    directory.mkdir(parents=True)
    inputs = directory / "inputs"
    for name, contents in files.items():
        path = inputs / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
    shutil.copyfile(SNAPSHOT / "LICENSE", inputs / "LICENSE")
    with TemporaryDirectory(prefix="rasterion-subsystem-") as scratch:
        work = Path(scratch)
        shutil.copytree(inputs, work, dirs_exist_ok=True)
        result = run_hdl(work, TOP, ["-f", FILE_LIST], plusargs=tuple(f"+{key}={value}" for key, value in plan.items()))
        for name in ("trace.vcd", "compile.log"):
            if (work / name).is_file():
                shutil.copyfile(work / name, directory / name)
    (directory / "stdout.log").write_text(result.stdout, encoding="utf-8")
    (directory / "stderr.log").write_text(result.stderr, encoding="utf-8")
    analyzed = analyze(result.stdout)
    status = result.status
    if result.status == "completed":
        if upstream and "PASS: SDRAM read bursts" in result.stdout:
            status = "passed"
        elif "DEADLINE " in result.stdout:
            status = "functional_mismatch"
            analyzed["first_mismatch"] = {"boundary": "progress_deadline"}
        elif not analyzed["complete"]:
            status = "checker_inconclusive"
        else:
            status = "functional_mismatch" if analyzed["mismatches"] else "passed"
    return {"status": status, "verilator": result.version, **analyzed}


def run(artifacts: Path, seed: int) -> bool:
    artifacts.mkdir(parents=True, exist_ok=True)
    clean, injected = source_files(False), source_files(True)
    plan = stimulus(seed)
    original = execute(source_files(False, upstream=True), {}, artifacts / "upstream", upstream=True)
    control = execute(clean, plan, artifacts / "clean")
    faulty = execute(injected, plan, artifacts / "fault")
    diff = "".join(unified_diff(clean[ADAPTER].decode().splitlines(keepends=True),
                                injected[ADAPTER].decode().splitlines(keepends=True),
                                fromfile=f"a/{ADAPTER}", tofile=f"b/{ADAPTER}"))
    (artifacts / "test-mutation.diff").write_text(diff, encoding="utf-8")
    passed = (original["status"] == control["status"] == "passed" and all(control["coverage"].values())
              and faulty["status"] == "functional_mismatch" and faulty["visible_symptom"] is not None
              and faulty["first_mismatch"]["boundary"] == "controller_read")
    manifest = {"schema_version": 1, "source_revision": REVISION, "seed": seed, "stimulus": plan,
                "hashes": {name: digest(contents) for name, contents in injected.items()}, "top": TOP,
                "verilator": faulty["verilator"], "base_hashes": PINNED, "first_mismatch": faulty["first_mismatch"],
                "visible_symptom": faulty["visible_symptom"], "fault": "test-only controller read address +1"}
    write_json(artifacts / "fault/replay.json", manifest)
    write_json(artifacts / "report.json", {"schema_version": 1, "fixture_passed": passed, "upstream": original,
                                           "clean": control, "fault": faulty, "seed": seed, "stimulus": plan})
    (artifacts / "report.md").write_text(
        "# Rasterion read-path diagnosis\n\n"
        f"Seed `{seed}`. Upstream bench `{original['status']}`. Clean `{control['status']}`. "
        f"Test-only fault `{faulty['status']}`.\n\n"
        f"- First incorrect transaction `{faulty['first_mismatch']}`.\n"
        f"- Downstream pixel FIFO symptom `{faulty['visible_symptom']}`.\n\n"
        "The simulated controller reads the address it received. An address one word ahead returns the next "
        "packed RGB565 pair, which the adapter and prefetch deliver to the pixel FIFO.\n\n"
        "[Trace and counts](report.json) · [Clean waveform](clean/trace.vcd) · [Fault waveform](fault/trace.vcd) · "
        "[Replay](fault/replay.json) · [Test-only change](test-mutation.diff)\n", encoding="utf-8",
    )
    return bool(passed)


def replay(manifest_path: Path, artifacts: Path) -> bool:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = source_files(True)
    hashes = {name: digest(contents) for name, contents in files.items()}
    plan = stimulus(manifest["seed"])
    if (manifest["schema_version"] != 1 or manifest["source_revision"] != REVISION or manifest["top"] != TOP
            or manifest["hashes"] != hashes or manifest["stimulus"] != plan):
        raise ValueError("subsystem replay metadata differs from the pinned fixture")
    if any((manifest_path.parent / "inputs" / name).read_bytes() != data for name, data in files.items()):
        raise ValueError("subsystem replay contains changed source inputs")
    result = execute(files, plan, artifacts)
    # Compare across JSON's tuple-to-array conversion.
    observed = json.loads(json.dumps(result))
    passed = (observed["status"] == "functional_mismatch" and observed["first_mismatch"] == manifest["first_mismatch"]
              and observed["visible_symptom"] == manifest["visible_symptom"])
    write_json(artifacts / "report.json", {"schema_version": 1, "reproduced": passed, **result})
    return passed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--replay", type=Path)
    args = parser.parse_args()
    return 0 if (replay(args.replay, args.artifacts) if args.replay else run(args.artifacts, args.seed)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
