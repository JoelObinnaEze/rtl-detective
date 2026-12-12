"""Trusted-local consumer seam and public synthetic command/result example."""

from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from .hdl import run_hdl
from .regression import SNAPSHOT, digest, write_json

FIXTURE = SNAPSHOT.parents[1] / "synthetic"
TOP = "tb_job_mmio"
SOURCES = ("job_mmio.sv", f"{TOP}.sv")
EXPECTED = {"checker_id": "result_readback", "cycle": 2, "expected": 27, "observed": 28}


def execute(files: dict[str, bytes], file_list: list[str], top: str, artifacts: Path,
            *, flags: tuple[str, ...] = ()) -> dict[str, object]:
    """Run explicitly trusted bytes and keep the serialized source and logs together."""
    with TemporaryDirectory(prefix="rtl-consumer-") as directory:
        work = Path(directory)
        artifacts.mkdir(parents=True)
        for name, data in files.items():
            relative = PurePosixPath(name)
            if relative.is_absolute() or ".." in relative.parts or ":" in name or "\\" in name:
                raise ValueError("trusted consumer files must have relative repository paths")
            for root in (work, artifacts / "inputs"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        result = run_hdl(work, top, file_list, flags=flags)
        for name in ("compile.log", "trace.vcd"):
            if (work / name).is_file():
                shutil.copyfile(work / name, artifacts / name)
    (artifacts / "stdout.log").write_text(result.stdout, encoding="utf-8")
    (artifacts / "stderr.log").write_text(result.stderr, encoding="utf-8")
    return {"status": result.status, "verilator": result.version, "stdout": result.stdout,
            "file_hashes": {name: digest(data) for name, data in files.items()}, "top": top, "file_list": file_list}


def synthetic_sources(injected: bool) -> dict[str, bytes]:
    sources = {name: (FIXTURE / name).read_bytes() for name in SOURCES}
    if injected:
        original = b"16'(saved) * 16'd3;"
        if sources[SOURCES[0]].count(original) != 1:
            raise ValueError("synthetic test mutation anchor changed")
        sources[SOURCES[0]] = sources[SOURCES[0]].replace(original, b"16'(saved) * 16'd3 + 16'd1;", 1)
    return sources


def synthetic_run(files: dict[str, bytes], artifacts: Path) -> dict[str, object]:
    result = execute(files, list(SOURCES), TOP, artifacts)
    stdout = result.pop("stdout")
    match = re.search(r"^CHECK (\w+) (\d+) (\d+) (\d+)$", stdout, re.MULTILINE)
    mismatch = None
    if result["status"] == "completed":
        if not re.search(r"^END 7$", stdout, re.MULTILINE):
            result["status"] = "checker_inconclusive"
        else:
            result["status"] = "functional_mismatch" if match else "passed"
            if match:
                mismatch = dict(zip(("checker_id", "cycle", "expected", "observed"),
                                    (match[1], int(match[2]), int(match[3]), int(match[4])), strict=True))
    result["first_mismatch"] = mismatch
    return result


def run(artifacts: Path) -> bool:
    control = synthetic_run(synthetic_sources(False), artifacts / "clean")
    fault = synthetic_run(synthetic_sources(True), artifacts / "fault")
    passed = control["status"] == "passed" and fault["first_mismatch"] == EXPECTED
    write_json(artifacts / "report.json", {"schema_version": 1, "synthetic": True, "fixture_passed": passed,
                                          "clean": control, "fault": fault})
    write_json(artifacts / "fault/replay.json", {"schema_version": 1, "synthetic": True, **fault})
    return passed


def replay(manifest: Path, artifacts: Path) -> bool:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    files = synthetic_sources(True)
    if (data["schema_version"] != 1 or data["synthetic"] is not True or data["top"] != TOP
            or data["file_list"] != list(SOURCES) or data["file_hashes"] != {name: digest(source) for name, source in files.items()}
            or any((manifest.parent / "inputs" / name).read_bytes() != source for name, source in files.items())):
        raise ValueError("unrecognized or changed synthetic replay input")
    result = synthetic_run(files, artifacts)
    passed = result["first_mismatch"] == data["first_mismatch"] == EXPECTED
    write_json(artifacts / "report.json", {"schema_version": 1, "synthetic": True, "reproduced": passed, **result})
    return passed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--replay", type=Path)
    args = parser.parse_args()
    return 0 if (replay(args.replay, args.artifacts) if args.replay else run(args.artifacts)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
