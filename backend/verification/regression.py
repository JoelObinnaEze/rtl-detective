"""Trusted Rasterion fixtures, portable replay evidence, and bounded reduction."""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from . import rasterion
from .rasterion import Cycle, Mismatch, Parameters
from .runner import SimulationOutcome, run_local_simulation

SCHEMA_VERSION = 1
REVISION = "6c326ffa6f8ea3d423ebe5f2a2eacbd335ca2d58"
REPOSITORY = "https://github.com/JoelObinnaEze/rasterion"
SOURCE_PATH = "rtl/memory/framebuffer_arbiter.sv"
SOURCE_HASH = "d98e498a8e506833b8c8b7b03ff3761a321556cc62a02573d3ef37dcc8b4a084"
SNAPSHOT = Path(__file__).resolve().parents[2] / "benchmark/snapshots/rasterion"
TEST_PLAN = "docs/RASTERION.md"
MAX_CYCLES = 256
PROFILES = {"stress": Parameters(4, 2), "production": Parameters()}
SIMULATION_LAYOUT = {
    "design_top": "framebuffer_arbiter",
    "simulation_top": "tb",
    "file_list": ["dut.sv", "tb.sv"],
}


@dataclass(frozen=True)
class Mutation:
    original: str
    replacement: str
    checker: str
    expected: int
    observed: int


CASES = {
    "rasterion-arbiter-clean": None,
    "rasterion-arbiter-watermark": Mutation(
        "int'(read_fifo_level) < READ_FIFO_LOW_WATER", "int'(read_fifo_level) <= READ_FIFO_LOW_WATER",
        "watermark_equal_acceptance", rasterion.RENDERER, rasterion.SCANOUT,
    ),
    "rasterion-arbiter-stall": Mutation(
        "slot_available = !memory_valid || memory_ready;", "slot_available = 1'b1;",
        "stall_acceptance", 0, rasterion.REFRESH_SOURCE,
    ),
    "rasterion-arbiter-refresh": Mutation(
        "if (refresh_valid) begin", "if (refresh_valid && !scanout_valid) begin",
        "refresh_priority_acceptance", rasterion.REFRESH_SOURCE, rasterion.SCANOUT,
    ),
    "rasterion-arbiter-write-cap": Mutation(
        "int'(consecutive_writes) >= MAX_CONSECUTIVE_WRITES", "int'(consecutive_writes) > MAX_CONSECUTIVE_WRITES",
        "write_cap_acceptance", rasterion.SCANOUT, rasterion.RENDERER,
    ),
}


def digest(content: bytes) -> str:
    return sha256(content).hexdigest()


def snapshot(case: str) -> tuple[bytes, str]:
    clean = (SNAPSHOT / SOURCE_PATH).read_bytes()
    if digest(clean) != SOURCE_HASH:
        raise ValueError("Rasterion source snapshot differs from its pinned SHA-256")
    mutation = CASES[case]
    if mutation is None:
        return clean, ""
    source = clean.decode("utf-8")
    if source.count(mutation.original) != 1:
        raise ValueError(f"cannot apply {case} test mutation unambiguously")
    mutated = source.replace(mutation.original, mutation.replacement, 1)
    diff = "".join(unified_diff(source.splitlines(keepends=True), mutated.splitlines(keepends=True),
                                fromfile=f"a/{SOURCE_PATH}", tofile=f"b/{SOURCE_PATH}"))
    return mutated.encode("utf-8"), diff


def signature(outcome: SimulationOutcome) -> dict[str, object] | None:
    if outcome.status != "functional_mismatch" or not outcome.failures:
        return None
    failure = asdict(outcome.failures[0])
    del failure["cycle"]
    return failure


def matches_fixture(outcome: SimulationOutcome, mutation: Mutation | None) -> bool:
    if mutation is None:
        return outcome.status == "passed"
    return signature(outcome) == {
        "checker_id": mutation.checker, "expected": mutation.expected, "observed": mutation.observed,
    }


@dataclass
class Reduction:
    original_cycles: int
    reduced_cycles: int
    trials: int = 0
    illegal_edits: int = 0
    rejected_simulations: int = 0
    elapsed_seconds: float = 0.0
    budget_exhausted: bool = False


def reduce_stimulus(
    stimulus: list[Cycle], original: SimulationOutcome, parameters: Parameters,
    run: Callable[[list[Cycle]], SimulationOutcome], max_trials: int,
) -> tuple[list[Cycle], SimulationOutcome, Reduction]:
    target = signature(original)
    if target is None or not 0 <= max_trials <= 32:
        raise ValueError("reduction requires a functional mismatch and a budget between 0 and 32 trials")
    start = time.monotonic()
    stats = Reduction(len(stimulus), len(stimulus))
    current, outcome = stimulus, original

    def attempt(candidate: list[Cycle]) -> bool:
        nonlocal current, outcome
        if candidate == current:
            return False
        try:
            rasterion.reference_trace(candidate, parameters)
        except ValueError:
            stats.illegal_edits += 1
            return False
        if stats.trials >= max_trials:
            stats.budget_exhausted = True
            return False
        stats.trials += 1
        result = run(candidate)
        if signature(result) != target:
            stats.rejected_simulations += 1
            return False
        current, outcome = candidate, result
        return True

    first_failure = original.failures[0].cycle
    attempt(stimulus[:first_failure + 1] + [tx for tx in stimulus[first_failure + 1:] if tx.rst])
    chunk = max(1, len(current) // 2)
    while chunk and not stats.budget_exhausted:
        start_index = 0
        while start_index < len(current) and not stats.budget_exhausted:
            end = start_index + chunk
            candidate = current[:start_index] + [tx for tx in current[start_index:end] if tx.rst] + current[end:]
            if not attempt(candidate):
                start_index = end
        chunk //= 2
    stats.reduced_cycles = len(current)
    stats.elapsed_seconds = round(time.monotonic() - start, 3)
    return current, outcome, stats


def write_json(path: Path, value: dict[str, object]) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run_fixture(source: bytes, stimulus: list[Cycle], parameters: Parameters, directory: Path) -> SimulationOutcome:
    directory.mkdir()
    dut = directory / SOURCE_PATH.split("/")[-1]
    dut.write_bytes(source)
    return run_local_simulation(dut, stimulus, parameters, directory, timeout_seconds=60)


def stimulus_hash(stimulus: list[dict[str, object]]) -> str:
    return digest(json.dumps(stimulus, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def identity(case: str, source: bytes) -> dict[str, object]:
    return {
        "repository": REPOSITORY, "revision": REVISION, "path": SOURCE_PATH, "base_sha256": SOURCE_HASH,
        "sha256": digest(source), "bundle_path": "inputs/dut.sv", "test_only_mutation": CASES[case] is not None,
    }


def _write_manifest(
    path: Path, case: str, source: bytes, stimulus: list[Cycle], outcome: SimulationOutcome, seed: int | None,
) -> None:
    cycles = [asdict(tx) for tx in stimulus]
    write_json(path, {
        "schema_version": SCHEMA_VERSION, "case": case, "contract": rasterion.CONTRACT_ID,
        "contract_version": rasterion.CONTRACT_VERSION, "checker_version": rasterion.CHECKER_VERSION,
        "source": identity(case, source), **SIMULATION_LAYOUT, "parameters": asdict(outcome.parameters),
        "testbench_sha256": digest(rasterion.render_testbench(stimulus, outcome.parameters).encode("utf-8")),
        "tools": {"verilator": outcome.simulator_version}, "seed": seed, "stimulus": cycles,
        "stimulus_sha256": stimulus_hash(cycles), "outcome": outcome.status,
        "failure_signature": signature(outcome),
    })


def _save_run(directory: Path, stem: str, outcome: SimulationOutcome, stimulus: list[Cycle]) -> dict[str, object]:
    def log_text(value: str | bytes) -> str:
        return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value

    (directory / f"{stem}.stdout.log").write_text(log_text(outcome.stdout), encoding="utf-8")
    (directory / f"{stem}.stderr.log").write_text(log_text(outcome.stderr), encoding="utf-8")
    waveform = None
    if outcome.trace_path is not None:
        waveform = f"{stem}.vcd"
        shutil.copyfile(outcome.trace_path, directory / waveform)
    result = {
        "status": outcome.status, "waveform": waveform, "verilator": outcome.simulator_version,
        "stdout": f"{stem}.stdout.log", "stderr": f"{stem}.stderr.log", "cycles": len(stimulus),
    }
    if outcome.failures:
        first: Mismatch = outcome.failures[0]
        trace, _ = rasterion.reference_trace(stimulus, outcome.parameters)
        result["first_mismatch"] = asdict(first)
        result["transaction_window"] = [
            {"cycle": index, "stimulus": asdict(stimulus[index]), "expected": asdict(trace[index][0]),
             "observed": asdict(outcome.observations[index])}
            for index in range(max(first.cycle - 2, 0), min(first.cycle + 3, len(stimulus)))
        ]
    return result


def regress(case: str, artifacts: Path, profile: str, seed: int | None, max_trials: int) -> bool:
    if not 0 <= max_trials <= 32:
        raise ValueError("max reduction trials must be between 0 and 32")
    if artifacts.exists() and any(artifacts.iterdir()):
        raise ValueError("provide an empty artifacts directory for this regression")
    clean, _ = snapshot("rasterion-arbiter-clean")
    source, diff = snapshot(case)
    parameters = PROFILES[profile]
    stimulus = rasterion.directed(parameters, seed)
    _, hits = rasterion.reference_trace(stimulus, parameters)
    artifacts.mkdir(parents=True, exist_ok=True)
    inputs = artifacts / "inputs"
    inputs.mkdir()
    (inputs / "dut.sv").write_bytes(source)
    (inputs / "clean.sv").write_bytes(clean)
    shutil.copyfile(SNAPSHOT / "LICENSE", inputs / "LICENSE")
    if diff:
        (artifacts / "test-mutation.diff").write_text(diff, encoding="utf-8")

    with TemporaryDirectory(prefix="rtl-regression-") as tmp:
        work = Path(tmp)
        control = run_fixture(clean, stimulus, parameters, work / "clean")
        original = run_fixture(source, stimulus, parameters, work / "full") if diff else control
        report = {
            "schema_version": SCHEMA_VERSION, "case": case, "profile": profile, "parameters": asdict(parameters),
            "seed": seed, "source": identity(case, source), "test_mutation_diff": "test-mutation.diff" if diff else None,
            "coverage": {"test_plan": TEST_PLAN, "measured_on": "clean", "hits": {}},
            "clean": _save_run(artifacts, "clean", control, stimulus),
            "full": _save_run(artifacts, "full", original, stimulus) if diff else None,
        }
        _write_manifest(artifacts / "replay.json", case, source, stimulus, original, seed)
        if control.status == "passed":
            report["coverage"]["hits"] = {name: hits[name] for name in rasterion.REQUIRED_BINS}
        uncovered = [name for name in rasterion.REQUIRED_BINS if not report["coverage"]["hits"].get(name)]
        report["coverage"]["uncovered_required_bins"] = uncovered
        success = control.status == "passed" and not uncovered and matches_fixture(original, CASES[case])
        if success and diff:
            trial = 0

            def rerun(candidate: list[Cycle]) -> SimulationOutcome:
                nonlocal trial
                trial += 1
                return run_fixture(source, candidate, parameters, work / f"trial-{trial}")

            reduced, result, stats = reduce_stimulus(stimulus, original, parameters, rerun, max_trials)
            report["reduction"] = asdict(stats)
            report["reduced"] = _save_run(artifacts, "reduced", result, reduced)
            _write_manifest(artifacts / "reduced-replay.json", case, source, reduced, result, seed)
        report["accepted"] = success
        write_json(artifacts / "report.json", report)
        _write_report(artifacts, report)
    return success


def _write_report(directory: Path, report: dict[str, object]) -> None:
    lines = [f"# {report['case']}", "", f"Fixture {'passed' if report['accepted'] else 'failed'}. "
             f"Rasterion revision `{REVISION}`. Profile `{report['profile']}`.", ""]
    for name in ("clean", "full", "reduced"):
        result = report.get(name)
        if result is None:
            continue
        wave = result["waveform"]
        lines.append(f"- **{name.title()}** `{result['status']}` over {result['cycles']} cycles. "
                     + (f"[Waveform]({wave}). " if wave else "") + f"[Log]({result['stderr']}).")
        if failure := result.get("first_mismatch"):
            lines.append(f"  Cycle {failure['cycle']} triggered `{failure['checker_id']}`. "
                         f"Expected `{failure['expected']}`, observed `{failure['observed']}`.")
    if report.get("test_mutation_diff"):
        lines.extend(["", "[Test-only mutation](test-mutation.diff)"])
    if stats := report.get("reduction"):
        lines.extend(["", f"Reduction retained {stats['reduced_cycles']} of {stats['original_cycles']} cycles "
                      f"in {stats['trials']} simulator trials. Budget exhausted: {stats['budget_exhausted']}."])
    uncovered = report["coverage"]["uncovered_required_bins"]
    lines.extend(["", f"Uncovered required bins: {', '.join(uncovered) or 'none'}.", "",
                  "See [the JSON report](report.json) for coverage counts and the transaction window. "
                  f"The test plan lives at `{TEST_PLAN}`.", ""])
    for manifest in ("replay.json", "reduced-replay.json"):
        if (directory / manifest).exists():
            lines.extend(["```sh", f"python -m backend.cli replay --manifest \"{(directory / manifest).as_posix()}\"", "```", ""])
    (directory / "report.md").write_text("\n".join(lines), encoding="utf-8")


def replay(manifest_path: Path, artifacts: Path | None = None) -> tuple[bool, Path]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or (
        manifest.get("schema_version"), manifest.get("contract"), manifest.get("contract_version"),
        manifest.get("checker_version"),
    ) != (SCHEMA_VERSION, rasterion.CONTRACT_ID, rasterion.CONTRACT_VERSION, rasterion.CHECKER_VERSION):
        raise ValueError("unsupported replay schema, contract or checker version")
    case = manifest.get("case")
    if not isinstance(case, str) or case not in CASES:
        raise ValueError("replay case must be a known Rasterion fixture")
    if any(manifest.get(key) != value for key, value in SIMULATION_LAYOUT.items()):
        raise ValueError("unsupported replay top or file list")
    trusted, _ = snapshot(case)
    if manifest.get("source") != identity(case, trusted):
        raise ValueError("replay source provenance differs from the pinned fixture")
    if (manifest_path.parent / "inputs/dut.sv").read_bytes() != trusted:
        raise ValueError("replay DUT contents differ from the pinned fixture")
    cycles = manifest.get("stimulus")
    if not isinstance(cycles, list) or not 1 <= len(cycles) <= MAX_CYCLES or stimulus_hash(cycles) != manifest.get("stimulus_sha256"):
        raise ValueError("invalid replay stimulus length or SHA-256")
    try:
        stimulus = [Cycle(**tx) for tx in cycles]
        parameters = Parameters(**manifest.get("parameters", {}))
    except TypeError as error:
        raise ValueError("invalid replay stimulus or parameters") from error
    if parameters not in PROFILES.values():
        raise ValueError("unsupported replay parameter profile")
    rasterion.reference_trace(stimulus, parameters)
    if digest(rasterion.render_testbench(stimulus, parameters).encode("utf-8")) != manifest.get("testbench_sha256"):
        raise ValueError("replay testbench differs from its recorded SHA-256")
    destination = artifacts or manifest_path.parent
    destination.mkdir(parents=True, exist_ok=True)
    output = Path(mkdtemp(prefix="replayed-", dir=destination))
    with TemporaryDirectory(prefix="rtl-replay-") as directory:
        result = run_fixture(trusted, stimulus, parameters, Path(directory) / "run")
        reproduced = (matches_fixture(result, CASES[case]) and manifest.get("outcome") == result.status
                      and manifest.get("failure_signature") == signature(result))
        report = _save_run(output, "replay", result, stimulus)
        report.update(schema_version=SCHEMA_VERSION, reproduced=reproduced, case=case,
                      source=identity(case, trusted), recorded_verilator=manifest.get("tools"))
        write_json(output / "report.json", report)
    return reproduced, output
