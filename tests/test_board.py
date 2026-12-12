import json

import pytest

from backend.verification import board


CAPTURES = board.BOARD.parent / "examples" / "tang-nano-20k"


@pytest.mark.parametrize(("name", "address", "word"), [
    ("clean", 50, 0xA001A000),
    ("fault", 51, 0xA003A002),
])
def test_pinned_capture_identity_and_first_read(name, address, word):
    report = json.loads((CAPTURES / "report.json").read_text(encoding="utf-8"))
    metadata = report["captures"][name]
    files, tag = board.inputs(name == "fault")
    raw = (CAPTURES / name / "uart.bin").read_bytes()
    assert board.digest(raw) == metadata["uart_sha256"]
    assert {key: board.digest(data) for key, data in files.items()} == metadata["source_hashes"]
    rows = board.decode_capture(raw, tag)
    assert rows[4]["scanout_pixel_address"] == rows[5]["memory_address"] == 100
    assert rows[6]["controller_read_n"] == 0 and rows[6]["controller_address"] == address
    assert rows[10]["fifo_write_valid"] == 1 and rows[10]["fifo_write_data"] == word
    assert [r["cycle"] for r in rows if r["write_committed"]] == [18, 22, 36]


def test_capture_rejects_wrong_image_truncation_corruption_and_missing_cycle():
    raw = (CAPTURES / "clean" / "uart.bin").read_bytes()
    _, tag = board.inputs(False)
    start = raw.index(b"RT" + tag + b"\0")
    frame = raw[start:start + board.ROW_SIZE * board.CYCLES]
    with pytest.raises(ValueError, match="build tag"):
        board.decode_capture(raw, board.inputs(True)[1])
    with pytest.raises(ValueError, match="two complete"):
        board.decode_capture(frame + frame[:-1], tag)
    with pytest.raises(ValueError, match="disagree"):
        board.decode_capture(frame + frame[:-1] + bytes([frame[-1] ^ 1]), tag)
    reordered = frame[:board.ROW_SIZE] + frame[:board.ROW_SIZE] + frame[2 * board.ROW_SIZE:]
    with pytest.raises(ValueError, match="cycle 1"):
        board.decode_capture(reordered * 2, tag)
