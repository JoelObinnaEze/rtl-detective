"""Capture the pinned Rasterion read-path experiment on a Tang Nano 20K."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from .regression import REVISION, SNAPSHOT, digest, write_json
from .subsystem import TOP, source_files, stimulus

BOARD = SNAPSHOT.parents[1] / "board"
GOWIN = Path("C:/Gowin/Gowin_V1.9.11.03_Education_x64")
IMAGE = Path("impl/pnr/tang_read_path.fs")
CYCLES = 38
ROW_SIZE = 24
FLAGS = ("memory_operation", "memory_valid", "memory_ready", "scanout_valid", "scanout_ready",
         "refresh_valid", "refresh_ready", "controller_read_n", "controller_write_n", "controller_ack",
         "complete", "fifo_write_valid", "write_committed", "write_protocol_error", "read_protocol_error")
FIELDS = ("scanout_pixel_address", "memory_address", "controller_address", "controller_data_len",
          "fifo_write_data", "controller_data_mask")


def inputs(fault: bool) -> tuple[dict[str, bytes], bytes]:
    files = {Path(name).name: data for name, data in source_files(fault).items() if name.startswith("rtl/")}
    for name in ("tang_read_path.sv", "tang_read_path.sdc", "tang_read_path.cst", "build.tcl"):
        files[name] = (BOARD / name).read_text(encoding="utf-8").encode()
    tag = bytes.fromhex(digest(b"".join(files[name] for name in sorted(files)))[:8])
    files["tang_read_path.sv"] = files["tang_read_path.sv"].replace(b"32'h00000000", b"32'h" + tag.hex().encode(), 1)
    return files, tag


def invoke(cmd: list, directory: Path, log: str, timeout: int = 120) -> str:
    result = subprocess.run(cmd, cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", timeout=timeout, check=False)
    (directory / log).write_text(result.stdout, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"command failed, see {directory / log}")
    return result.stdout


def build(directory: Path, gowin: Path, fault: bool) -> dict:
    files, tag = inputs(fault)
    directory.mkdir(parents=True)
    for name, data in files.items():
        (directory / name).write_bytes(data)
    invoke([gowin / "IDE/bin/gw_sh.exe", "build.tcl"], directory, "build.log")
    image = directory / IMAGE
    if not image.exists():
        raise RuntimeError(f"missing image, see {directory / 'build.log'}")
    header = image.read_text(encoding="ascii").splitlines()[:16]
    metadata = {line[2:].split(": ", 1)[0]: line.split(": ", 1)[1] for line in header if ": " in line}
    result = {"source_revision": REVISION, "build_tag": tag.hex(), "image_sha256": digest(image.read_bytes()),
              "gowin": metadata["Tool Version"], "user_code": metadata["UserCode"],
              "part": metadata["Part Number"], "source_hashes": {name: digest(body) for name, body in files.items()}}
    timing = (image.parent / "tang_read_path_tr_content.html").read_text(encoding="utf-8")
    for kind in ("Setup", "Hold"):
        match = re.search(rf"Numbers of {kind} Violated Endpoints</td>\s*<td>(\d+)</td>", timing)
        if not match or int(match[1]):
            raise RuntimeError(f"{kind} timing check failed, see {image.parent}")
    result["timing"] = {"clock_mhz": 27, "setup_violations": 0, "hold_violations": 0}
    write_json(directory / "build.json", result)
    return result


def reference_rows(path: Path) -> list[dict]:
    from vcdvcd import VCDVCD

    vcd = VCDVCD(str(path))
    signals = {name.split(".")[1].split("[")[0]: vcd[name] for name in vcd.signals
               if name.startswith(TOP + ".") and name.count(".") == 1}
    rows = []
    for tick, value in signals["clk"].tv:
        if value != "1" or signals["rst"][tick - 1] == "1":
            continue
        row = {name: int(signals[name][tick - 1], 2) for name in ("cycle", *FLAGS, *FIELDS)}
        if not row["fifo_write_valid"]:
            row["fifo_write_data"] = 0
        rows.append(row)
    if [row["cycle"] for row in rows] != list(range(CYCLES)):
        raise ValueError("expected the 38 active cycles of the seed-42 simulation")
    return rows


def decode_capture(data: bytes, tag: bytes) -> list[dict]:
    prefix = b"RT" + tag
    offset = data.find(prefix + b"\0")
    size = ROW_SIZE * CYCLES
    if offset < 0 or len(data) < offset + 2 * size:
        raise ValueError("two complete transmissions with the expected build tag are required")
    frame = data[offset:offset + size]
    if frame != data[offset + size:offset + size * 2]:
        raise ValueError("the two serial transmissions disagree")
    rows = []
    for cycle in range(CYCLES):
        packet = frame[cycle * ROW_SIZE:(cycle + 1) * ROW_SIZE]
        if packet[:6] != prefix or packet[6] != cycle:
            raise ValueError(f"unexpected board packet at cycle {cycle}")
        flags = int.from_bytes(packet[7:9], "big")
        row = {"cycle": cycle, "memory_operation": flags >> 14}
        for bit, name in enumerate(reversed(FLAGS[1:])):
            row[name] = (flags >> bit) & 1
        pos = 9
        for name, width in zip(FIELDS, (3, 3, 3, 1, 4, 1), strict=True):
            row[name] = int.from_bytes(packet[pos:pos + width], "big")
            pos += width
        rows.append(row)
    return rows


def recorded_signals() -> dict:
    """Serve the pinned trace as compact columns. This never opens a device."""
    bundle = BOARD.parent / "examples" / "tang-nano-20k"
    report = json.loads((bundle / "report.json").read_text(encoding="utf-8"))
    signals = {}
    for name in ("clean", "fault"):
        metadata = report["captures"][name]
        data = (bundle / name / "uart.bin").read_bytes()
        if digest(data) != metadata["uart_sha256"]:
            raise ValueError("recorded capture checksum mismatch")
        rows = decode_capture(data, bytes.fromhex(metadata["build_tag"]))
        signals[name] = {key: [row[key] for row in rows] for key in (*FLAGS, *FIELDS)}
    return {"cycles": CYCLES, "seed": report["seed"], **signals}


def programmer(gowin: Path) -> list:
    return [gowin / "Programmer/bin/programmer_cli.exe", "--device", "GW2AR-18C",
            "--cable-index", "1", "--frequency", "2.5MHz"]


def read_code(gowin: Path, directory: Path, log: str) -> str:
    result = invoke([*programmer(gowin), "--operation_index", "0"], directory, log)
    code = re.search(r"User Code is: (0x[0-9a-fA-F]+)", result)
    if "ID Code is: 0x0000081B" not in result or not code:
        raise RuntimeError("expected GW2AR-18C on cable 1")
    return code[1]


def capture(directory: Path, gowin: Path, port: str, metadata: dict, reference: list[dict]) -> dict:
    import serial

    image = directory / IMAGE
    if digest(image.read_bytes()) != metadata["image_sha256"]:
        raise ValueError("bitstream hash changed after build")
    invoke([*programmer(gowin), "--operation_index", "2", "--fsFile", str(image.resolve())],
           directory, "program.log")
    with serial.Serial(port, baudrate=115200, timeout=4) as receiver:
        data = receiver.read(ROW_SIZE * CYCLES * 4)
    if read_code(gowin, directory, "readback.log") != metadata["user_code"]:
        raise RuntimeError("board user code differs from the generated image")
    (directory / "uart.bin").write_bytes(data)
    rows = decode_capture(data, bytes.fromhex(metadata["build_tag"]))
    result = {**metadata, "captured_utc": datetime.now(timezone.utc).isoformat(),
              "uart_sha256": digest(data), **summarize(rows, reference)}
    write_json(directory / "observations.json", {"rows": rows, "summary": result})
    return result


def summarize(rows: list[dict], reference: list[dict]) -> dict:
    differences = [{"cycle": i, "reference": ref, "board": board}
                   for i, (ref, board) in enumerate(zip(reference, rows, strict=True)) if ref != board]
    return {"cycles": len(rows), "differences": differences,
            "controller_reads": [[r["cycle"], r["controller_address"]] for r in rows if not r["controller_read_n"]],
            "fifo_words": [[r["cycle"], f"0x{r['fifo_write_data']:08X}"] for r in rows if r["fifo_write_valid"]],
            "write_commits": [r["cycle"] for r in rows if r["write_committed"]]}


def replay(bundle: Path, root: Path) -> bool:
    """Verify recorded UART bytes against new simulations without touching hardware."""
    report = json.loads((bundle / "report.json").read_text(encoding="utf-8"))
    if (report["schema_version"] != 1 or report["seed"] != 42 or report["stimulus"] != stimulus(42)
            or set(report["captures"]) != {"clean", "fault"}):
        raise ValueError("expected paired seed-42 captures")
    checks = {}
    for name, metadata in report["captures"].items():
        files, tag = inputs(name == "fault")
        data = (bundle / name / "uart.bin").read_bytes()
        if (metadata["source_revision"] != REVISION or metadata["build_tag"] != tag.hex()
                or metadata["source_hashes"] != {key: digest(value) for key, value in files.items()}
                or metadata["uart_sha256"] != digest(data)):
            raise ValueError(f"{name} capture or source identity changed")
        rows = decode_capture(data, tag)
        summary = summarize(rows, reference_rows(root / "reference" / name / "trace.vcd"))
        checks[name] = {**summary, "agrees_with_report": all(metadata[k] == v for k, v in summary.items())}
    passed = all(c["agrees_with_report"] and not c["differences"] for c in checks.values())
    write_json(root / "replay.json", {"matched": passed, "captures": checks})
    print(f"Recorded UART captures matched both simulations: {passed}.")
    return passed


def run_pair(root: Path, reference: Path, gowin: Path, port: str, builds: dict) -> bool:
    from serial.tools import list_ports

    device = next((p for p in list_ports.comports() if p.device == port), None)
    if device is None or (device.vid, device.pid) != (0x0403, 0x6010) or not (device.serial_number or "").endswith("B"):
        raise ValueError("select the Tang Nano 20K onboard UART (FTDI channel B)")
    if set(builds) != {"clean", "fault"}:
        raise ValueError("both clean and fault images are required")
    simulation = json.loads((reference / "report.json").read_text(encoding="utf-8"))
    if not simulation["fixture_passed"] or simulation["seed"] != 42 or simulation["stimulus"] != stimulus(42):
        raise ValueError("a passing paired seed-42 reference is required")
    expected = {name: reference_rows(reference / name / "trace.vcd") for name in builds}
    original = read_code(gowin, root, "before.log")
    results = {}
    try:
        for name, metadata in builds.items():
            results[name] = capture(root / name, gowin, port, metadata, expected[name])
    finally:
        # Gowin operation 1 reloads the existing boot image from flash.
        invoke([*programmer(gowin), "--operation_index", "1"], root, "reload.log")
        time.sleep(3)
        restored = read_code(gowin, root, "after.log")
    passed = original == restored and all(not result["differences"] for result in results.values())
    report = {"schema_version": 1, "seed": 42, "stimulus": simulation["stimulus"],
              "board": "Tang Nano 20K", "device_id": "0x0000081B", "programming": "volatile SRAM",
              "controller": "synthesized address-derived response model", "uart": "115200 8N1",
              "matched": passed, "before": original, "after_reload": restored, "captures": results}
    write_json(root / "report.json", report)
    print(f"Matched both references: {passed}. Initial code {original}, after reload {restored}.")
    return passed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--gowin", type=Path, default=GOWIN)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--port", help="Program volatile SRAM and capture on FTDI channel B, e.g. COM4")
    mode.add_argument("--replay", type=Path, help="Directory containing report.json and both UART captures")
    args = parser.parse_args()
    from .subsystem import run

    root = args.artifacts.resolve()
    root.mkdir(parents=True)
    if not run(root / "reference", 42):
        raise RuntimeError("the seed-42 simulation failed its acceptance checks")
    if args.replay:
        return 0 if replay(args.replay, root) else 1
    gowin = args.gowin.resolve()
    builds = {name: build(root / name, gowin, name == "fault") for name in ("clean", "fault")}
    return 0 if run_pair(root, root / "reference", gowin, args.port, builds) else 1


if __name__ == "__main__":
    raise SystemExit(main())
