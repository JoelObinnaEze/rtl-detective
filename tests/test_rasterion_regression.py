import json
import shutil
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from backend.verification import rasterion, regression
from backend.verification.runner import SimulationOutcome


@pytest.mark.parametrize("parameters", regression.PROFILES.values())
def test_directed_traffic_covers_each_required_bin(parameters: rasterion.Parameters) -> None:
    stimulus = rasterion.directed(parameters, seed=42)
    assert stimulus == rasterion.directed(parameters, seed=42)
    assert stimulus != rasterion.directed(parameters, seed=43)
    _, coverage = rasterion.reference_trace(rasterion.directed(parameters), parameters)
    assert all(coverage[name] > 0 for name in rasterion.REQUIRED_BINS)


def test_scoreboard_checks_acceptance_refill_and_reset_at_the_edge() -> None:
    params = regression.PROFILES["stress"]
    stimulus = [
        rasterion.Cycle(rst=True),
        rasterion.Cycle(level=4, scanout=8, length=3, write=20, data=7),
        rasterion.Cycle(ready=False, scanout=8, length=3),
        rasterion.Cycle(scanout=8, length=3),
        rasterion.Cycle(rst=True),
    ]
    trace, _ = rasterion.reference_trace(stimulus, params)
    observed = [item for item, _ in trace]
    write = rasterion.Request(rasterion.WRITE, 20, 7)
    read = rasterion.Request(rasterion.READ, 8, length=3)
    assert observed[1] == rasterion.Observation(1, rasterion.RENDERER, None, write)
    assert observed[2] == rasterion.Observation(2, 0, None, write)
    assert observed[3] == rasterion.Observation(3, rasterion.SCANOUT, write, read)
    assert observed[4] == rasterion.Observation(4, 0, None, None)
    assert rasterion.compare(stimulus, params, observed) == []
    assert rasterion.check_observations(stimulus, observed[:-1])
    observed[2] = replace(observed[2], registered=read)
    assert rasterion.compare(stimulus, params, observed) == [rasterion.Mismatch(2, "stall_stability", write, read)]


def test_reduction_rejects_changed_signatures_and_illegal_source_edits() -> None:
    params = regression.PROFILES["stress"]
    stimulus = [
        rasterion.Cycle(rst=True),
        rasterion.Cycle(level=4, scanout=8, length=3, write=20),
        rasterion.Cycle(scanout=8, length=3),
        rasterion.Cycle(),
    ]
    original = SimulationOutcome("functional_mismatch", params, [rasterion.Mismatch(3, "example", 1, 2)],
                                 [], "", "", "fixture", None)

    def run(edited: list[rasterion.Cycle]) -> SimulationOutcome:
        rasterion.reference_trace(edited, params)
        return replace(original, failures=[rasterion.Mismatch(1, "example", 1, 4)])

    reduced, outcome, stats = regression.reduce_stimulus(stimulus, original, params, run, max_trials=12)
    assert reduced == stimulus
    assert outcome is original
    assert stats.trials == stats.rejected_simulations > 0
    assert stats.illegal_edits > 0


def test_compile_failure_cannot_match_an_expected_functional_mismatch() -> None:
    outcome = SimulationOutcome("compile_failure", regression.PROFILES["stress"], [], [], "", "", "fixture", None)
    assert not regression.matches_fixture(outcome, regression.CASES["rasterion-arbiter-watermark"])


def test_moved_replay_runs_only_with_pinned_source_and_intact_stimulus(tmp_path: Path, monkeypatch) -> None:
    case = "rasterion-arbiter-clean"
    parameters = regression.PROFILES["stress"]
    source, _ = regression.snapshot(case)
    stimulus = rasterion.directed(parameters)
    original = tmp_path / "original"
    (original / "inputs").mkdir(parents=True)
    (original / "inputs/dut.sv").write_bytes(source)
    result = SimulationOutcome("passed", parameters, [], [], "", "", "fixture", None)
    regression._write_manifest(original / "replay.json", case, source, stimulus, result, None)
    bundle = tmp_path / "moved"
    shutil.move(original, bundle)

    def run(data, cycles, params, _directory):
        assert (data, cycles, params) == (source, stimulus, parameters)
        return result

    monkeypatch.setattr(regression, "run_fixture", run)
    matched, output = regression.replay(bundle / "replay.json")
    assert matched
    assert json.loads((output / "report.json").read_text(encoding="utf-8"))["reproduced"]

    (bundle / "inputs/dut.sv").write_bytes(b"altered")
    with pytest.raises(ValueError, match="DUT contents"):
        regression.replay(bundle / "replay.json")
    (bundle / "inputs/dut.sv").write_bytes(source)
    manifest = bundle / "replay.json"
    contents = json.loads(manifest.read_text(encoding="utf-8"))
    contents["stimulus"] = [asdict(cycle) for cycle in stimulus[:-1]]
    regression.write_json(manifest, contents)
    with pytest.raises(ValueError, match="stimulus length or SHA-256"):
        regression.replay(manifest)
