import json

import pytest

from backend.held_out import MANIFEST, PARAMS, bounded_text, complete_provider_pairs, corpus_source, random_traffic
from backend.verification import consumer, formal, subsystem, uvm
from backend.verification.hdl import HdlRun
from backend.verification.rasterion import reference_trace
from backend.verification.regression import digest


@pytest.mark.parametrize(("mode", "status", "expected"), [
    ("bmc", "PASS", "bounded_pass"), ("prove", "PASS", "proved"), ("bmc", "FAIL", "counterexample"),
    ("cover", "PASS", "cover_reached"), ("cover", "FAIL", "inconclusive"), ("prove", "ERROR", "inconclusive"),
    ("prove", "UNKNOWN", "inconclusive"), ("bmc", "TIMEOUT", "inconclusive"),
])
def test_formal_verdict_requires_the_actual_mode_and_status(mode, status, expected):
    assert formal.verdict(mode, status) == expected


def test_subsystem_reports_controller_address_before_the_pixel_word_symptom():
    report = subsystem.analyze("\n".join((
        "TRACE 4 prefetch_accepted 100 1", "TRACE 5 arbiter_output 0 100 1 0",
        "TRACE 6 controller_read 51 1 0", "TRACE 10 adapter_response 2684592130",
        "TRACE 10 pixel_fifo_word 0 2684592130", "END 4 3 24 2 1 2",
    )))
    assert report["first_mismatch"]["boundary"] == "controller_read"
    assert report["visible_symptom"]["boundary"] == "pixel_fifo_word"
    assert not report["complete"]


def test_manifest_pins_each_fixture_and_keeps_families_in_one_split():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    families = {}
    for case in manifest["cases"]:
        assert digest(corpus_source(case["id"])) == case["source_sha256"]
        assert families.setdefault(case["family"], case["split"]) == case["split"]
    assert set(manifest["screening_seeds"]).isdisjoint(manifest["adjudication_seeds"])


def test_seeded_trials_are_legal_repeatable_and_cover_full_read_payload_width():
    seed = 19
    stimulus = random_traffic(seed)
    assert stimulus == random_traffic(seed)
    assert stimulus != random_traffic(seed + 1)
    trace, _ = reference_trace(stimulus, PARAMS)
    assert any(item.registered and item.registered.length >= 128 for item, _ in trace)


def test_evidence_budget_does_not_split_a_multibyte_character():
    text, stats = bounded_text("éé", 3)
    assert text == "é"
    assert stats == {"available_bytes": 4, "provided_bytes": 2, "truncated": True}


def test_blocked_or_unpaired_provider_replies_do_not_form_a_live_comparison():
    raw = {"repeat": 1, "arm": "raw_logs", "model_calls": 1, "model": "test"}
    structured = {**raw, "arm": "structured_replay"}
    assert complete_provider_pairs([{"repairs": [raw, {**structured, "provider_failure": "HTTP 402"}]}]) == 0
    assert complete_provider_pairs([{"repairs": [raw, {**structured, "repeat": 2}]}]) == 0
    assert complete_provider_pairs([{"repairs": [raw, structured]}]) == 1


def test_uvm_requires_a_completed_summary_and_the_reported_scoreboard_error():
    transcript = "UVMRESULT 1 3 1 1 1 1 1 1 1 1 1 1 1 1 1\nUVMCHECK watermark_equal_acceptance 2 2 1\nUVM_ERROR : 1\nUVM_FATAL : 0"
    run = HdlRun("completed", "Verilator 5.050", transcript, "")
    assert uvm.analyze(run)["status"] == "functional_mismatch"
    assert uvm.analyze(HdlRun("compile_failure", run.version, transcript, ""))["status"] == "compile_failure"


def test_consumer_rejects_parent_paths_before_running_a_bench(tmp_path):
    with pytest.raises(ValueError, match="relative repository paths"):
        consumer.execute({"../bad.sv": b"test"}, ["../bad.sv"], "tb", tmp_path / "report")
