"""Build the fixed example simulations once in the Docker build stage."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from .packs import get_contract_pack
from .runner import EXAMPLE_BINARIES, SimulationParameters, example_key, run_local_simulation


def build() -> None:
    root = Path(__file__).resolve().parents[2] / "benchmark"
    EXAMPLE_BINARIES.mkdir()
    for case in json.loads((root / "manifests/cases.json").read_text(encoding="utf-8")):
        params = SimulationParameters(**{name: case[name] for name in
                                         ("contract_id", "data_width", "depth", "requesters") if name in case})
        transactions = get_contract_pack(params.contract_id).regression_transactions(params)
        with TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            result = run_local_simulation(root / case["source"], transactions, params, workspace, 120)
            if result.status != case["expected"] or not result.simulator_version or not result.trace_path:
                raise RuntimeError(f"{case['id']} failed build validation: {result.status} {result.stderr[-500:]}")
            target = EXAMPLE_BINARIES / example_key(workspace, result.simulator_version)
            shutil.copyfile(workspace / "obj_dir/sim", target)
            target.chmod(0o555)
            print(f"Built {case['id']}")


if __name__ == "__main__":
    build()
