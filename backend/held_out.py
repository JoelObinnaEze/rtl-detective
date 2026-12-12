"""Frozen Rasterion detection and paired repair benchmark."""

from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from dataclasses import asdict
from difflib import unified_diff
from functools import partial
from pathlib import Path
from random import Random

from .providers.nebius import DEFAULT_BASE_URL, DEFAULT_MODEL_ID, ModelReply, NebiusProvider, PatchAction, ProviderError
from .verification import rasterion
from .verification.formal import mutate_service, run_task, version
from .verification.regression import (PROFILES, REVISION, SNAPSHOT, SOURCE_HASH, digest, reduce_stimulus,
                                      run_fixture, signature, snapshot, write_json)
from .verification.runner import docker_available, run_container_simulation
from .verification.security import PatchRejected, apply_candidate_patch, hash_locked_assets, restore_module_header

MANIFEST = SNAPSHOT.parents[1] / "manifests/held-out-v1.json"
FIXTURE = MANIFEST.with_name("recorded-response-v1.json")
PARAMS = PROFILES["stress"]
DETECTION_ARMS = ("directed", "seeded", "formal")
REPAIR_ARMS = ("raw_logs", "structured_replay")


def corpus_source(case: str) -> bytes:
    clean, _ = snapshot("rasterion-arbiter-clean")
    if case == "service-guard":
        return mutate_service(clean)
    if case == "read-length":
        original = b"selected_data_len = scanout_data_len;"
        if clean.count(original) != 2:
            raise ValueError("expected one read-length assignment in each scanout branch")
        return clean.replace(original, b"selected_data_len = {1'b0, scanout_data_len[6:0]};")
    return snapshot(f"rasterion-arbiter-{case}")[0]


def random_traffic(seed: int) -> list[rasterion.Cycle]:
    random = Random(seed)
    pending = rasterion.Scoreboard(PARAMS)
    counters: Counter[str] = Counter()
    commands = []
    lengths = [0, 1, 127, 128, 254, 255]
    for cycle in range(36):
        reset = cycle in {0, 20}
        scanout, write = pending.held_scanout, pending.held_write
        if not reset and scanout is None and random.randrange(4) != 0:
            scanout = (random.getrandbits(32), random.choice(lengths))
        if not reset and write is None and random.randrange(4) != 0:
            write = (random.getrandbits(32), random.getrandbits(16))
        tx = rasterion.Cycle(rst=reset, ready=random.randrange(4) != 0, level=random.choice((0, 3, 4, 5, 4096, 65534)),
                             scanout=scanout[0] if scanout and not reset else None,
                             length=scanout[1] if scanout and not reset else 0,
                             write=write[0] if write and not reset else None,
                             data=write[1] if write and not reset else 0,
                             refresh=not reset and (pending.held_refresh or random.randrange(8) == 0))
        pending.sample(cycle, tx, counters)
        commands.append(tx)
    return commands


def summarize(outcome) -> dict[str, object]:
    return {"status": outcome.status, "first_mismatch": asdict(outcome.failures[0]) if outcome.failures else None,
            "verilator": outcome.simulator_version}


def detect(source: bytes, directory: Path, seeded: list[rasterion.Cycle], *, formal: bool):
    directed = rasterion.directed(PARAMS)
    evidence = None
    results = {}
    for arm, stimulus in (("directed", directed), ("seeded", seeded)):
        if evidence is not None:
            results[arm] = {"status": "detected", "stage": "directed", "simulation_skipped": True}
            continue
        outcome = run_fixture(source, stimulus, PARAMS, directory / arm)
        status = "detected" if outcome.status == "functional_mismatch" else outcome.status
        results[arm] = {**summarize(outcome), "status": status, "stage": arm}
        if status == "detected":
            evidence = (stimulus, outcome)
    if evidence is not None:
        stage = "directed" if results["directed"]["status"] == "detected" else "seeded"
        results["formal"] = {"status": "detected", "stage": stage, "formal_skipped": True}
    elif formal:
        result = run_task(source, directory / "formal", "bounded")
        status = "detected" if result["verdict"] == "counterexample" else (
            "passed" if result["verdict"] == "bounded_pass" and results["seeded"]["status"] == "passed"
            and results["directed"]["status"] == "passed" else "inconclusive"
        )
        results["formal"] = {"status": status, "stage": "formal", "formal_result": result}
    return results, evidence


def bounded_text(text: str, budget: int) -> tuple[str, dict[str, object]]:
    raw = text.encode("utf-8")
    bounded = raw[:budget].decode("utf-8", errors="ignore")
    return bounded, {"available_bytes": len(raw), "provided_bytes": len(bounded.encode()), "truncated": len(raw) > budget}


def recorded_proposal() -> ModelReply[PatchAction]:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    source, _ = snapshot(data["candidate_snapshot"])
    return ModelReply(PatchAction(diagnosis=data["diagnosis"], source_lines=source.decode().splitlines()),
                      data["provider"], "offline-repair-v1", 0, {}, None)


def repair(source: bytes, arm: str, evidence: str, test_cycles, adjudication_cycles, directory: Path,
           *, recorded: bool, provider: NebiusProvider | None, evidence_budget: int, reduction_seconds: float):
    start = time.monotonic()
    evidence, text_stats = bounded_text(evidence, evidence_budget)
    directory.mkdir()
    original = directory / "original.sv"
    original.write_bytes(source)
    project_root = SNAPSHOT.parents[2]
    before = hash_locked_assets(project_root)
    extra_locks = (MANIFEST, Path(__file__), Path(rasterion.__file__))
    locked = [digest(path.read_bytes()) for path in extra_locks]
    prompt = ("Rasterion framebuffer arbiter. At a rising edge, refresh has priority, then low-water scanout or "
              "scanout forced by the write cap, then renderer, then scanout fallback. A stalled occupied slot "
              "accepts no new request and preserves its payload. Reset flushes the slot. Writes saturate the "
              "counter and accepted scanout or refresh clears it. This task uses watermark 4 and write cap 2.\n"
              f"Evidence:\n{evidence}\n\nDUT source:\n{source.decode()}")
    report = {"arm": arm, "evidence": text_stats, "model_calls": 0, "provider_latency_ms": None, "usage": {},
              "screening": "not_run", "adjudication": "not_run", "measured_inference_cost": None}
    (directory / "evidence.txt").write_text(evidence, encoding="utf-8")
    if recorded or provider is not None:
        try:
            report["model_calls"] = 0 if recorded else 1
            reply = recorded_proposal() if recorded else provider.propose_patch(prompt)
            report.update(model=reply.model_id, provider_latency_ms=reply.latency_ms, usage=reply.usage)
            proposed = restore_module_header(source.decode(), "\n".join(reply.value.source_lines) + "\n")
            diff = "".join(unified_diff(source.decode().splitlines(keepends=True), proposed.splitlines(keepends=True),
                                        fromfile="a/dut.sv", tofile="b/dut.sv"))
            (directory / "proposed.diff").write_text(diff, encoding="utf-8", newline="\n")
            candidate = apply_candidate_patch(original, diff, directory / "patch", rasterion.CONTRACT_ID)
            if recorded:
                # The offline canned response is locally executable only when every source byte is known.
                clean, _ = snapshot("rasterion-arbiter-clean")
                if candidate.read_text(encoding="utf-8").encode("utf-8") != clean:
                    raise PatchRejected("recorded candidate differs from the trusted fixture")
                simulate = partial(run_fixture, clean)
            else:
                simulate = partial(run_container_simulation, candidate, timeout_seconds=90)
            screened = simulate(test_cycles, PARAMS, directory / "screened")
            report["screening"] = screened.status
            report["screening_result"] = summarize(screened)
            if screened.status == "passed":
                checked = simulate(adjudication_cycles, PARAMS, directory / "adjudicated")
                report["adjudication"] = checked.status
                report["adjudication_result"] = summarize(checked)
        except ProviderError as error:
            report["provider_failure"] = str(error)
        except PatchRejected as error:
            report["screening"] = "patch_rejected"
            report["rejection_reason"] = str(error)
    unchanged = (before == hash_locked_assets(project_root)
                 and locked == [digest(path.read_bytes()) for path in extra_locks])
    report.update(locked_assets_unchanged=unchanged, candidate_passed_independent_tests=(
        unchanged and report["screening"] == report["adjudication"] == "passed"),
        elapsed_seconds=round(time.monotonic() - start + reduction_seconds, 3))
    return report


def aggregate(records: list[dict[str, object]]) -> dict[str, object]:
    bugs = [row for row in records if row["kind"] == "injected"]
    clean = [row for row in records if row["kind"] == "clean"]
    detection = {}
    for arm in DETECTION_ARMS:
        observed = [(row, row["detection"].get(arm, {"status": "not_run"})["status"]) for row in records]
        detection[arm] = {
            "detected": sum(status == "detected" and row["kind"] == "injected" for row, status in observed),
            "known_buggy": len(bugs), "false_alarms": sum(status == "detected" and row["kind"] == "clean"
                                                         for row, status in observed), "clean": len(clean),
            "inconclusive": [row["id"] for row, status in observed if status not in {"detected", "passed"}],
        }
    repairs = {}
    for arm in REPAIR_ARMS:
        trials = [trial for row in records for trial in row.get("repairs", []) if trial["arm"] == arm]
        screened = [trial for trial in trials if trial["screening"] == "passed" and trial["locked_assets_unchanged"]]
        completed = [trial for trial in screened if trial["adjudication"] in {"passed", "functional_mismatch"}]
        repairs[arm] = {
            "attempted_trials": len(trials), "screening_accepted": len(screened),
            "independently_accepted": sum(trial["candidate_passed_independent_tests"] for trial in trials),
            "false_accepts": sum(trial["adjudication"] == "functional_mismatch" for trial in completed),
            "screening_accepted_with_completed_adjudication": len(completed),
            "inconclusive_adjudications": len(screened) - len(completed),
            "provider_failures": sum("provider_failure" in trial for trial in trials),
            "model_calls": sum(trial["model_calls"] for trial in trials),
            "reported_tokens": sum(trial["usage"].get("total_tokens", 0) for trial in trials),
            "end_to_end_seconds": round(sum(trial["elapsed_seconds"] for trial in trials), 3),
        }
    reductions = [row for row in records if "reduction" in row]
    original_cycles = sum(row["reduction"]["original_cycles"] for row in reductions)
    reduced_cycles = sum(row["reduction"]["reduced_cycles"] for row in reductions)
    return {"detection": detection, "repair": repairs, "reduction": {
        "attempted_cases": len(reductions), "reproduced": sum(row["replay_reproduced"] for row in reductions),
        "original_cycles": original_cycles, "reduced_cycles": reduced_cycles,
        "retained_ratio": round(reduced_cycles / original_cycles, 4) if original_cycles else None,
        "elapsed_seconds": round(sum(row["reduction"]["elapsed_seconds"] for row in reductions), 3),
    }}


def complete_provider_pairs(records: list[dict[str, object]]) -> int:
    complete = 0
    for row in records:
        replies_by_repeat: dict[int, set[str]] = {}
        for trial in row["repairs"]:
            if trial["model_calls"] and "model" in trial and "provider_failure" not in trial:
                replies_by_repeat.setdefault(trial["repeat"], set()).add(trial["arm"])
        complete += sum(arms == set(REPAIR_ARMS) for arms in replies_by_repeat.values())
    return complete


def run(artifacts: Path, mode: str, repeats: int) -> bool:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if manifest["source_revision"] != REVISION or manifest["source_sha256"] != SOURCE_HASH:
        raise ValueError("held-out manifest and pinned design provenance differ")
    if not 1 <= repeats <= 3:
        raise ValueError("repeat count must be between one and three")
    if mode == "live" and not docker_available():
        raise RuntimeError("the Docker worker is required to judge live model candidates")
    provider = None
    if mode == "live":
        provider = NebiusProvider(os.getenv("NEBIUS_API_KEY", ""), os.getenv("NEBIUS_MODEL_ID") or DEFAULT_MODEL_ID,
                                  base_url=os.getenv("NEBIUS_BASE_URL", DEFAULT_BASE_URL), retries=0,
                                  max_tokens=manifest["max_output_tokens"])
        provider.verify_model()
    artifacts.mkdir(parents=True)
    directed = rasterion.directed(PARAMS)
    mixed = directed + [tx for seed in manifest["screening_seeds"] for tx in random_traffic(seed)]
    adjudication = [tx for seed in manifest["adjudication_seeds"] for tx in random_traffic(seed)]
    records = []
    for case in manifest["cases"]:
        if case["split"] != "evaluation" or (mode == "recorded" and case["id"] != "stall"):
            continue
        source = corpus_source(case["id"])
        if digest(source) != case["source_sha256"]:
            raise ValueError(f"frozen source hash differs for case {case['id']}")
        directory = artifacts / case["id"]
        directory.mkdir()
        detections, evidence = detect(source, directory, mixed, formal=mode != "recorded")
        row = {**case, "source_sha256": digest(source), "detection": detections, "repairs": []}
        if mode != "detection" and evidence:
            full, initial = evidence
            reduced, _, stats = reduce_stimulus(full, initial, PARAMS, lambda trial: run_fixture(
                source, trial, PARAMS, directory / f"reduce-{time.monotonic_ns()}"), max_trials=4)
            first = initial.failures[0].cycle
            raw_logs = f"{initial.stdout}\n{initial.stderr}"
            oracle, _ = rasterion.reference_trace(full, PARAMS)
            window = range(max(0, first - 1), min(first + 2, len(full)))
            structured = json.dumps({"signature": signature(initial), "reduced_stimulus": [asdict(tx) for tx in reduced],
                                     "first_observations": [{"input": asdict(full[i]), "expected": asdict(oracle[i][0]),
                                                             "observed": asdict(initial.observations[i])} for i in window]},
                                    separators=(",", ":"))
            row["reduction"] = asdict(stats)
            row["replay_reproduced"] = signature(run_fixture(source, reduced, PARAMS, directory / "replayed")) == signature(initial)
            for number in range(repeats):
                order = REPAIR_ARMS if number % 2 == 0 else REPAIR_ARMS[::-1]
                for arm in order:
                    trial = repair(source, arm, raw_logs if arm == "raw_logs" else structured,
                                   reduced + mixed, adjudication, directory / f"{number + 1}-{arm}",
                                   recorded=mode == "recorded", provider=provider,
                                   evidence_budget=manifest["evidence_budget_bytes_per_arm"],
                                   reduction_seconds=stats.elapsed_seconds if arm == "structured_replay" else 0.0)
                    row["repairs"].append({"repeat": number + 1, **trial})
        elif evidence is None and case["kind"] == "injected":
            row["repair_eligibility"] = "requires a reproducible simulation mismatch"
        records.append(row)
    summary = aggregate(records)
    report = {"schema_version": 1, "manifest_sha256": digest(MANIFEST.read_bytes()), "mode": mode,
              "repeat_count": repeats, "limits": {key: manifest[key] for key in ("evidence_budget_bytes_per_arm",
                         "attempts_per_trial", "max_output_tokens")}, "source_revision": REVISION,
              "formal_tools": {"sby": version("sby", "--version"), "yosys": version("yosys", "-V"),
                               "z3": version("z3", "--version")}, "summary": summary, "records": records}
    if mode == "live":
        report["complete_provider_pairs"] = complete_provider_pairs(records)
    write_json(artifacts / "results.json", report)
    if mode == "recorded":
        return all(summary["repair"][arm]["independently_accepted"] == repeats for arm in REPAIR_ARMS)
    for row in records:
        detected = next((arm for arm in DETECTION_ARMS if row["detection"][arm]["status"] == "detected"), None)
        if detected != row["first_arm"] or (row["kind"] == "clean" and row["detection"]["formal"]["status"] != "passed"):
            return False
        if detected in {"directed", "seeded"} and row["detection"][detected]["first_mismatch"]["checker_id"] != row["checker"]:
            return False
    return mode != "live" or report["complete_provider_pairs"] > 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("detection", "recorded", "live"), default="detection")
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    try:
        accepted = run(args.artifacts, args.mode, args.repeats)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(2, f"{error}\n")
    print(args.artifacts / "results.json")
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
