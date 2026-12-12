"""Independent framebuffer-arbiter properties and simulation cross-check."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from difflib import unified_diff
from pathlib import Path

from . import rasterion
from .regression import (PROFILES, REVISION, SNAPSHOT, SOURCE_HASH, _save_run, digest, run_fixture, snapshot,
                         stimulus_hash, write_json)

ASSETS = SNAPSHOT.parents[1] / "formal"
TASK_MODES = {"bounded": "bmc", "prove": "prove", "cover": "cover"}
SERVICE_GUARD = "int'(consecutive_writes) >= MAX_CONSECUTIVE_WRITES"


def verdict(mode: str, status: str) -> str:
    return {
        ("bmc", "PASS"): "bounded_pass", ("prove", "PASS"): "proved",
        ("cover", "PASS"): "cover_reached", ("bmc", "FAIL"): "counterexample",
        ("prove", "FAIL"): "counterexample",
    }.get((mode, status), "inconclusive")


def formal_command(args: tuple[str, ...], workspace: Path | None = None) -> list[str]:
    bin_path = os.getenv("RTL_FORMAL_WSL_BIN")
    if os.name != "nt" or not bin_path:
        return list(args)
    command = ["wsl", "-d", "Ubuntu"]
    if workspace is not None:
        local = workspace.resolve()
        command += ["--cd", f"/mnt/{local.drive[0].lower()}/{local.as_posix()[3:]}"]
    return command + ["--", "env", f"PATH={bin_path}:/usr/bin:/bin", *args]


def version(*args: str) -> str | None:
    try:
        result = subprocess.run(formal_command(args), capture_output=True, text=True, timeout=15, check=False,
                                encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def run_task(source: bytes, workspace: Path, task: str) -> dict[str, object]:
    workspace = workspace.resolve()
    workspace.mkdir(parents=True)
    for name in ("arbiter.sby", "formal_arbiter.sv"):
        shutil.copyfile(ASSETS / name, workspace / name)
    (workspace / "dut.sv").write_bytes(source)
    try:
        command = formal_command(("sby", "-d", "result", "arbiter.sby", task), workspace)
        result = subprocess.run(command, cwd=workspace, capture_output=True, text=True, timeout=150, check=False,
                                encoding="utf-8", errors="replace")
        (workspace / "sby.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        status_path = workspace / "result/status"
        status = status_path.read_text(encoding="utf-8").split()[0] if status_path.is_file() else "ERROR"
    except (OSError, subprocess.TimeoutExpired) as error:
        (workspace / "sby.log").write_text(str(error), encoding="utf-8")
        status = "TIMEOUT" if isinstance(error, subprocess.TimeoutExpired) else "ERROR"
    trace_files = sorted((workspace / "result").glob("engine_*/trace*.vcd"))
    mode = TASK_MODES[task]
    return {"mode": mode, "depth": 12 if mode != "prove" else None, "status": status,
            "verdict": verdict(mode, status), "source_sha256": digest(source),
            "waveforms": [str(path.relative_to(workspace)) for path in trace_files]}


def witness_cycles(waveform: Path) -> list[rasterion.Cycle]:
    from vcdvcd import VCDVCD

    trace = VCDVCD(str(waveform))
    scope = "formal_arbiter."
    cycles = []
    for time, _ in trace["smt_step"].tv:
        def signal(name: str) -> int:
            return int(trace[scope + name][time], 2)

        scan, write = signal("scanout_valid"), signal("write_valid")
        cycles.append(rasterion.Cycle(
            rst=bool(signal("rst")), ready=bool(signal("memory_ready")), level=signal("read_fifo_level"),
            scanout=signal("scanout_address") if scan else None, length=signal("scanout_data_len") if scan else 0,
            write=signal("write_address") if write else None, data=signal("write_data") if write else 0,
            refresh=bool(signal("refresh_valid")),
        ))
        # SMTBMC includes a state after the sampled failing edge and may append an empty clock tick.
        if signal("scanout_service_EN") and not signal("accepted") & rasterion.SCANOUT:
            return cycles
    raise ValueError("witness does not contain a failing scanout service edge")


def mutate_service(clean: bytes) -> bytes:
    original = clean.decode("utf-8")
    if original.count(SERVICE_GUARD) != 1:
        raise ValueError("cannot locate the independent service mutation")
    return original.replace(SERVICE_GUARD, f"({SERVICE_GUARD} && read_fifo_level != 16'hffff)").encode("utf-8")


def replay_witness(manifest: Path, artifacts: Path) -> bool:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    clean, _ = snapshot("rasterion-arbiter-clean")
    mutant = mutate_service(clean)
    cycles = data["stimulus"]
    if (data["source_sha256"] != digest(mutant) or data["stimulus_sha256"] != stimulus_hash(cycles)
            or data["parameters"] != {"watermark": 4, "write_cap": 2}):
        raise ValueError("formal replay differs from the recorded candidate, parameters or stimulus")
    stimulus = [rasterion.Cycle(**tx) for tx in cycles]
    params = PROFILES["stress"]
    rasterion.reference_trace(stimulus, params)
    artifacts.mkdir(parents=True)
    tested = run_fixture(mutant, stimulus, params, artifacts / "work")
    passed = (tested.status == "functional_mismatch" and tested.failures[0].checker_id == "write_cap_acceptance"
              and tested.failures[0].expected == rasterion.SCANOUT and tested.failures[0].observed == rasterion.RENDERER)
    write_json(artifacts / "report.json", {"schema_version": 1, "reproduced": passed,
                                          **_save_run(artifacts, "witness-replay", tested, stimulus)})
    return passed


def run(artifacts: Path) -> bool:
    from dataclasses import asdict

    artifacts.mkdir(parents=True, exist_ok=True)
    clean, _ = snapshot("rasterion-arbiter-clean")
    candidate = mutate_service(clean)
    diff = "".join(unified_diff(clean.decode().splitlines(keepends=True), candidate.decode().splitlines(keepends=True),
                                fromfile="a/dut.sv", tofile="b/dut.sv"))
    (artifacts / "test-candidate.diff").write_text(diff, encoding="utf-8")
    params = PROFILES["stress"]
    screening = rasterion.directed(params)
    sim = run_fixture(candidate, screening, params, artifacts / "screening-work")
    controls = {task: run_task(clean, artifacts / f"clean-{task}", task) for task in TASK_MODES}
    independent = run_task(candidate, artifacts / "candidate-bounded", "bounded")
    report = {
        "schema_version": 1, "source_revision": REVISION, "base_sha256": SOURCE_HASH,
        "parameters": asdict(params), "tools": {"sby": version("sby", "--version"),
                                               "yosys": version("yosys", "-V"), "z3": version("z3", "--version")},
        "assumptions": ["one initial synchronous reset", "requests idle during reset",
                        "source valid and payload stable until accepted", "refresh acceptance restarts service window",
                        "downstream readiness unrestricted"],
        "harness_sha256": digest((ASSETS / "formal_arbiter.sv").read_bytes()),
        "control": controls, "screening": _save_run(artifacts, "screening", sim, screening),
        "candidate": independent, "candidate_diff": "test-candidate.diff", "witness_replay": None,
    }
    replay_verified = False
    if independent["verdict"] == "counterexample" and independent["waveforms"]:
        wave = artifacts / "candidate-bounded" / independent["waveforms"][0]
        try:
            cycles = witness_cycles(wave)
            rasterion.reference_trace(cycles, params)
            serialized = [asdict(tx) for tx in cycles]
            write_json(artifacts / "witness-stimulus.json", {"schema_version": 1, "source_sha256": digest(candidate),
                                                          "parameters": asdict(params), "stimulus": serialized,
                                                          "stimulus_sha256": stimulus_hash(serialized)})
            tested = run_fixture(candidate, cycles, params, artifacts / "witness-work")
            report["witness_replay"] = _save_run(artifacts, "witness-replay", tested, cycles)
            replay_verified = (tested.status == "functional_mismatch"
                               and tested.failures[0].checker_id == "write_cap_acceptance"
                               and tested.failures[0].expected == rasterion.SCANOUT
                               and tested.failures[0].observed == rasterion.RENDERER)
        except (KeyError, ValueError, ImportError) as error:
            report["witness_replay"] = {"status": "inconclusive", "reason": str(error)}
    controls_passed = all(controls[task]["verdict"] == wanted for task, wanted in
                          (("bounded", "bounded_pass"), ("prove", "proved"), ("cover", "cover_reached")))
    accepted = controls_passed and sim.status == "passed" and replay_verified
    report["fixture_passed"] = accepted
    report["candidate_verdict"] = "rejected" if independent["verdict"] == "counterexample" else "inconclusive"
    write_json(artifacts / "report.json", report)
    (artifacts / "report.md").write_text(
        "# Independent arbiter checks\n\n"
        f"- Clean bounded check `{controls['bounded']['verdict']}`.\n"
        f"- Clean unbounded proof `{controls['prove']['verdict']}`.\n"
        f"- Clean cover checks `{controls['cover']['verdict']}`.\n"
        f"- Test candidate screened as `{sim.status}`. [Screening waveform](screening.vcd).\n"
        f"- Independent candidate result `{independent['verdict']}`. [Candidate diff](test-candidate.diff).\n"
        f"- Counterexample reproduced in simulation `{replay_verified}`.\n\n"
        + ("[Solver waveform](candidate-bounded/result/engine_0/trace.vcd) · "
           "[Stimulus](witness-stimulus.json) · [Simulation waveform](witness-replay.vcd)\n\n" if replay_verified else "") +
        "[Full record](report.json)\n", encoding="utf-8",
    )
    return accepted


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--replay", type=Path, help="run saved witness inputs without solver tools")
    args = parser.parse_args()
    return 0 if (replay_witness(args.replay, args.artifacts) if args.replay else run(args.artifacts)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
