"""Run the Rasterion UVM replay against clean and watermark-mutated DUTs."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from . import rasterion
from .hdl import HdlRun, run_hdl
from .regression import PROFILES, REVISION, SNAPSHOT, digest, snapshot, write_json
from .runner import _verilator

UVM_REVISION = "656f20d087370a7c742e00188d20bbf30fa95339"
BENCH = SNAPSHOT.parents[1] / "uvm/arbiter_uvm.sv"
TOP = "arbiter_uvm_top"


def stimulus_text(stimulus: list[rasterion.Cycle]) -> str:
    return "".join(" ".join(map(str, (int(tx.rst), int(tx.ready), tx.level, int(tx.scanout is not None),
                                      tx.scanout or 0, tx.length, int(tx.write is not None), tx.write or 0,
                                      tx.data, int(tx.refresh)))) + "\n" for tx in stimulus)


def analyze(run: HdlRun) -> dict[str, object]:
    summary = re.search(r"UVMRESULT ((?:\d+ ){14}\d+)", run.stdout)
    mismatch = re.search(r"UVMCHECK (\w+) (\d+) (\d+) (\d+)", run.stdout)
    has_fatal = not re.search(r"UVM_FATAL\s*:\s*0\b", run.stdout)
    status = run.status if run.status != "completed" else "checker_inconclusive"
    totals = {}
    if run.status == "completed" and summary and not has_fatal:
        failed, cycles, *hits = map(int, summary.group(1).split())
        totals = dict(zip(rasterion.REQUIRED_BINS, hits, strict=True))
        errors = re.search(r"UVM_ERROR\s*:\s*(\d+)\b", run.stdout)
        if errors and int(errors.group(1)) == failed:
            status = ("functional_mismatch" if mismatch else "checker_inconclusive") if failed else "passed"
    return {"status": status, "verilator": run.version, "coverage": totals,
            "cycles": int(summary.group(1).split()[1]) if summary else None,
            "first_mismatch": {"checker_id": mismatch[1], "cycle": int(mismatch[2]),
                               "expected": int(mismatch[3]), "observed": int(mismatch[4])} if mismatch else None}


def run(checkout: Path, artifacts: Path) -> bool:
    rev = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    dirty = subprocess.check_output(["git", "-C", str(checkout), "status", "--porcelain"], text=True).strip()
    if rev != UVM_REVISION or dirty:
        raise ValueError(f"use a clean CHIPS Alliance UVM checkout at {UVM_REVISION}")
    artifacts.mkdir(parents=True, exist_ok=True)
    params = PROFILES["stress"]
    stimulus = rasterion.directed(params)
    reference, _ = rasterion.reference_trace(stimulus, params)
    watermark = next(item.cycle for item, reason in reference if reason == "watermark_equal")
    clean, _ = snapshot("rasterion-arbiter-clean")
    mutant, diff = snapshot("rasterion-arbiter-watermark")
    with TemporaryDirectory(prefix="rtl-uvm-") as temp:
        work = Path(temp)
        shutil.copytree(checkout / "src", work / "uvm")
        shutil.copyfile(BENCH, work / BENCH.name)
        (work / "clean.sv").write_bytes(clean)
        (work / "injected.sv").write_bytes(mutant.replace(b"module framebuffer_arbiter #(",
                                                         b"module framebuffer_arbiter_injected #("))
        (work / "stimulus.txt").write_text(stimulus_text(stimulus), encoding="utf-8")
        baseline = run_hdl(work, TOP, ["uvm/uvm_pkg.sv", "clean.sv", "injected.sv", BENCH.name],
                           flags=("-Iuvm", "+define+UVM_NO_DPI", "--timescale-override", "1ns/1ps", "--coverage-user"),
                           plusargs=("+verilator+coverage+file+clean.dat",), timeout=480, jobs=4)
        injected = HdlRun("not_run", baseline.version, "", "clean UVM binary was unavailable")
        if baseline.status == "completed":
            executable = "./obj_dir/sim.exe" if os.name == "nt" else "./obj_dir/sim"
            test = _verilator([executable, "+injected", "+verilator+coverage+file+injected.dat"], work, 30)
            injected = HdlRun("completed" if test.returncode == 0 else "simulator_error", baseline.version,
                              test.stdout, test.stderr)
        for name in ("compile.log", "clean.vcd", "injected.vcd", "clean.dat", "injected.dat", "stimulus.txt"):
            if (work / name).is_file():
                shutil.copyfile(work / name, artifacts / name)
    for name, result in (("clean", baseline), ("injected", injected)):
        (artifacts / f"{name}.stdout.log").write_text(result.stdout, encoding="utf-8")
        (artifacts / f"{name}.stderr.log").write_text(result.stderr, encoding="utf-8")
    control, test = analyze(baseline), analyze(injected)
    expected = {"checker_id": "watermark_equal_acceptance", "cycle": watermark, "expected": 2, "observed": 1}
    passed = (control["status"] == "passed" and control["cycles"] == len(stimulus)
              and all(control["coverage"].get(name, 0) for name in rasterion.REQUIRED_BINS)
              and test["status"] == "functional_mismatch" and test["first_mismatch"] == expected)
    write_json(artifacts / "report.json", {"schema_version": 1, "fixture_passed": passed, "uvm_revision": rev,
                                           "rasterion_revision": REVISION, "clean_sha256": digest(clean),
                                           "mutant_sha256": digest(mutant), "parameters": asdict(params),
                                           "testbench_sha256": digest(BENCH.read_bytes()), "clean": control,
                                           "injected": test, "expected_mismatch": expected,
                                           "validation": "executed" if passed else "pending"})
    (artifacts / "test-mutation.diff").write_text(diff, encoding="utf-8")
    (artifacts / "report.md").write_text(
        f"# Rasterion UVM replay\n\nClean `{control['status']}`. Injected `{test['status']}`.\n\n"
        f"First injected mismatch `{test['first_mismatch']}`.\n\n"
        "[Coverage and evidence](report.json) · [Clean transcript](clean.stdout.log) · "
        "[Injected transcript](injected.stdout.log)\n", encoding="utf-8",
    )
    return bool(passed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uvm-checkout", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    args = parser.parse_args()
    return 0 if run(args.uvm_checkout, args.artifacts) else 1


if __name__ == "__main__":
    raise SystemExit(main())
