"""Multi-file Verilator runs for explicitly trusted local or pinned fixtures."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .runner import _verilator, _version


@dataclass(frozen=True)
class HdlRun:
    status: str
    version: str | None
    stdout: str
    stderr: str


def _text(value: str | bytes | None) -> str:
    return value.decode(errors="replace") if isinstance(value, bytes) else value or ""


def run_hdl(workspace: Path, top: str, files: list[str], *, flags: tuple[str, ...] = (),
            plusargs: tuple[str, ...] = (), timeout: int = 120, jobs: int = 2) -> HdlRun:
    version = _version(workspace)
    if version is None:
        return HdlRun("infrastructure_failure", None, "", "Verilator not found")
    command = ["verilator", "--binary", "--timing", "--trace", "--assert", "--Wno-fatal", "--top-module", top,
               "-j", str(jobs), "--Mdir", "obj_dir", "-o", "sim", *flags, *files]
    try:
        compiled = _verilator(command, workspace, timeout)
        (workspace / "compile.log").write_text(compiled.stdout + compiled.stderr, encoding="utf-8")
        if compiled.returncode != 0:
            return HdlRun("compile_failure", version, compiled.stdout, compiled.stderr)
        binary = "./obj_dir/sim.exe" if os.name == "nt" else "./obj_dir/sim"
        run = _verilator([binary, *plusargs], workspace, timeout)
    except subprocess.TimeoutExpired as error:
        return HdlRun("simulation_timeout", version, _text(error.stdout), _text(error.stderr))
    except OSError as error:
        return HdlRun("infrastructure_failure", version, "", str(error))
    return HdlRun("completed" if run.returncode == 0 else "simulator_error", version, run.stdout, run.stderr)
