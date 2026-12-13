# RTL Investigator

[![CI](https://github.com/JoelObinnaEze/rtl-detective/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/JoelObinnaEze/rtl-detective/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

**SystemVerilog verification and FPGA debugging with Python, Verilator, UVM and formal methods.** RTL Investigator finds the first incorrect transaction, reduces the failing input and replays it against a proposed fix.

[Explore the FPGA traces](https://joelobinnaeze.github.io/rtl-detective/) · [Run verification](https://joelobinnaeze.github.io/rtl-detective/#verify) · [Run locally](#run-the-arbiter-example) · [Test plan](docs/RASTERION.md) · [Original repair demo (2:26)](https://youtu.be/XPPq5EEomiE)

## Rasterion · Where did the wrong pixels come from?

In a framebuffer read, the first pair of pixels was shifted by two positions. The trace shows that the arbiter delivered the right pixel address. **Four cycles before the bad FIFO write**, the SDRAM adapter issued a read one word too far ahead.

[![The clean and injected runs both request pixel 100. At cycle 6 the word address changes from 50 to 51. At cycle 10 the first FIFO word changes from 0xA001A000 to 0xA003A002.](docs/assets/rasterion-trace.svg)](docs/BOARD.md)

This was a deliberate fault in a test copy of [Rasterion](https://github.com/JoelObinnaEze/rasterion). Both Tang Nano 20K recordings matched their respective Verilator simulations across **38 sampled cycles each**. The FPGA used a synthesized controller model. The experiment ends at the FIFO write interface and leaves physical SDRAM and display behavior untested.

Open the [trace explorer](https://joelobinnaeze.github.io/rtl-detective/) at cycle 6. Select **Next difference** to jump to the shifted pixels at cycle 10. Filter the inspector to compare only the changed signals, or export both captures as CSV. GitHub Pages serves this view without contacting Render. Only live verification needs the backend, which may take a minute to wake up.

[Transaction log](benchmark/examples/rasterion-subsystem-summary.json) · [Board report](benchmark/examples/tang-nano-20k/report.json) · [Capture method](docs/BOARD.md) · [RTL harness](benchmark/board/tang_read_path.sv)

## Verification results

| Experiment | Measured result | Evidence |
|---|---|---|
| Arbiter regression | Reduced a 14-cycle failure to 3 cycles while preserving the wrong grant. The clean UVM run hit all 13 required coverage bins. | [Scoreboard](backend/verification/rasterion.py) · [UVM results](benchmark/examples/rasterion-uvm-summary.json) |
| Independent check | A test candidate passed directed simulation. A formal counterexample reproduced in Verilator in four cycles. The clean arbiter proved all four properties under the documented assumptions. | [Candidate diff and verdict](docs/FORMAL.md#measured-independent-rejection) · [Waveform](benchmark/examples/rasterion-formal-witness.vcd) |
| Held-out detection | Directed tests found 2 of 4 injected faults. Seeded traffic raised that to 3, and formal checks found the fourth. The one clean control raised no alarm. | [Corpus and limits](docs/HELD_OUT.md) · [Results](benchmark/examples/held-out-detection.json) |

## Run the arbiter example

When the read FIFO level equals 4 and both clients are waiting, the renderer should win. A test-only change from `<` to `<=` gives the grant to scanout instead. The scoreboard catches it at cycle 2. After reduction the same failure occurs at cycle 1, between two resets.

Run from the repository root with Docker. The first build downloads dependencies. The regression runs offline without an API key or FPGA.

```sh
docker build -t rtl-investigator .
docker run --rm --network none rtl-investigator sh -ec "python -m backend.cli regress --case rasterion-arbiter-watermark --artifacts artifacts/demo && python -m backend.cli replay --manifest artifacts/demo/reduced-replay.json && cat artifacts/demo/report.md"
```

Expect `Fixture passed` and `watermark_equal_acceptance`. The fixture succeeds when the clean design passes and the injected bug produces the expected mismatch. The renderer mask is `2` and the observed scanout mask is `1`. [Inspect the three-cycle waveform](benchmark/examples/rasterion-watermark.vcd).

### Keep the reports and waveforms

With Python 3.11+, Verilator 5.050, GNU Make and a C++ compiler, run the following in a virtual environment. Use a fresh output directory.

```sh
python -m pip install -r requirements.lock
python -m backend.cli regress --case rasterion-arbiter-watermark --artifacts artifacts/demo
python -m backend.cli replay --manifest artifacts/demo/replay.json
python -m backend.cli replay --manifest artifacts/demo/reduced-replay.json
```

Open `artifacts/demo/report.md` for the waveforms and mutation diff. The JSON report records coverage and the first mismatch. [GitHub Actions](https://github.com/JoelObinnaEze/rtl-detective/actions/workflows/ci.yml) publishes these files and the offline FPGA comparison in `rasterion-arbiter-evidence`.

## How the tools fit together

- **Regression CLI** — The [runner](backend/verification/regression.py) checks the pinned RTL, drives Verilator, compares clocked transactions with a Python reference model and reduces failures. [Formal and UVM checks](docs/FORMAL.md) provide independent evidence. [Consumer examples](docs/CONSUMERS.md) cover the framebuffer path and a synthetic MMIO fixture.
- **Repair workbench** — The [web app](https://joelobinnaeze.github.io/rtl-detective/) targets synchronous FIFOs and round-robin arbiters. NVIDIA Nemotron proposes a patch. The host replays the failure, runs a separate regression and checks verification file hashes. The [workbench guide](docs/WORKBENCH.md) covers FastAPI, SQLite, simulator isolation and the CLI.

The [original evaluation](docs/EVALUATION.md) includes one live repair. The newer held-out study measures defect detection only. Provider billing blocked the live repair comparison, so the recorded CI trials establish no model repair rate.

The repository, package and command retain the name `rtl-detective`. The original workbench was built for the Nebius × NVIDIA Global AI Hackathon. [Changelog](CHANGELOG.md) · [Apache 2.0](LICENSE) · [Rasterion MIT license](benchmark/snapshots/rasterion/LICENSE)
