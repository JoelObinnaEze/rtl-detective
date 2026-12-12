# Rasterion framebuffer arbiter regression

The DUT is the [framebuffer arbiter at Rasterion revision `6c326ff`](https://github.com/JoelObinnaEze/rasterion/blob/6c326ffa6f8ea3d423ebe5f2a2eacbd335ca2d58/rtl/memory/framebuffer_arbiter.sv). The byte-for-byte snapshot and its upstream MIT license are in [`benchmark/snapshots/rasterion`](../benchmark/snapshots/rasterion). The runner verifies the upstream SHA-256 before deriving any test-only variants. Each report records the source revision, clean hash, and hash of the bytes sent to Verilator.

## Test plan

The bench drives inputs before the rising edge, samples valid/ready acceptance and consumption at that edge, then samples the registered output after it settles. The scoreboard derives selection from the stimulus, its model of the single output slot, and its count of accepted writes. It checks consumption of the queued request, the source handshake, and the post-edge registered request in that order. It compares operation, address, write data, and read length. At the first disagreement the report retains the stimulus, expected transaction, and sampled transaction around that cycle. Source masks `1`, `2`, and `4` stand for scanout, renderer, and refresh.

| Behavior | Directed stimulus | Required coverage bins |
|---|---|---|
| Watermark priority | Concurrent reads and writes below, at, and above the watermark, including a free slot at equality | `watermark_below`, `watermark_equal`, `watermark_above` |
| Refresh | Refresh arrives during a stall with both other sources pending and takes the first available slot | `triple_contention`, `refresh_after_stall` |
| Output slot | Stall an occupied slot, release backpressure, and consume and refill on the same edge | `stall_enter`, `stall_release`, `consume_refill` |
| Write count | Reach the write cap, accept another write with no scanout pending, then force scanout under contention | `writes_below_cap`, `writes_at_cap`, `write_cap_scanout` |
| Scanout fallback | Offer scanout above the watermark with no write pending and the counter below cap | `scanout_fallback` |
| Reset | Assert reset while a request is queued and check that it is discarded | `busy_reset` |

The accepted-write counter saturates at the configured cap. An accepted read, an accepted refresh, or reset clears it. An idle or stalled cycle preserves the count. A source holds valid and its payload until accepted or reset. Refresh has no payload. Coverage counts come from the checked clean run. Required bins with zero hits fail the fixture and are listed in `report.json`.

## Run the cases

Use Verilator 5.050, GNU Make, a C++ toolchain and Python 3.11+ with `requirements.lock` installed. On Windows the existing runner uses MSYS2 UCRT64. Each regression takes an empty output directory.

```sh
python -m backend.cli regress --case rasterion-arbiter-watermark --artifacts artifacts/watermark
python -m backend.cli regress --case rasterion-arbiter-stall --artifacts artifacts/stall
python -m backend.cli regress --case rasterion-arbiter-refresh --artifacts artifacts/refresh
python -m backend.cli regress --case rasterion-arbiter-write-cap --artifacts artifacts/write-cap
python -m backend.cli regress --case rasterion-arbiter-clean --profile production --seed 42 --artifacts artifacts/production
```

The default stress profile uses watermark 4 and cap 2. The production profile uses watermark 256 and cap 32. `--seed` appends deterministic randomized traffic after the directed sequence. Each mutation fixture passes when the clean control passes with all required coverage and the mutation reaches its specified checker with the expected mismatch. Compilation failure, simulator failure, timeout, and missing observations have distinct outcomes. The `regress` exit status is 0 for a fixture that met its expectations, 1 for a disagreement, and 2 for a workload input error.

## Replay and evidence

```sh
python -m backend.cli replay --manifest artifacts/watermark/replay.json
python -m backend.cli replay --manifest artifacts/watermark/reduced-replay.json
```

Move the whole evidence directory to move a replay. `replay` verifies the pinned source, versioned checker identity, and stimulus hash, then regenerates the bench and compares the observed result with the manifest. It writes a replay report and waveform under `replayed-*` and succeeds when the result matches. The reducer drops the suffix after the first failure and tries removing blocks of cycles, retaining reset edges and checking source handshakes for legality. Each legal proposal runs through Verilator. Its first mismatch must preserve the checker ID and exact expected and observed values. `--max-reduction-trials` sets the simulation budget. The full manifest remains available alongside the reduced one.

The CI smoke runs the watermark regression, full and reduced replays, [recorded FPGA comparison](BOARD.md), and recorded repair trials with networking disabled. Its `rasterion-arbiter-evidence` artifact holds the manifest, source inputs, mutation diff, logs, JSON and Markdown reports, and VCDs. Open `tang-replay/replay.json` for the comparison with fresh simulations. The GitHub runner needs no physical board or provider key.

## Measured watermark case

On Verilator 5.050, the clean stress run hit all 13 required bins. The checker sampled one contention opportunity below the watermark, one at equality, one above, and seven cycles that consumed and refilled the output slot. The injected defect first accepted scanout instead of renderer at cycle 2 of the 14-cycle run. Reduction retained both reset edges and the failing acceptance in 3 cycles after 4 simulation trials. The failure moved to cycle 1 with the same checker and source masks. Both manifests reproduced when run from a relocated evidence directory.

## Release status

The release includes arbiter simulation and replay, [formal and UVM validation](FORMAL.md), [the subsystem diagnosis and consumer integration status](CONSUMERS.md), and [the held-out detection and repair benchmark](HELD_OUT.md). The [original evaluation](EVALUATION.md) records 10 expected outcomes, 54 FIFO seed/configuration runs, and one live repair for the original contracts.

| Gate | Result |
|---|---|
| Arbiter and replay | Clean stress and production profiles passed. Full and reduced watermark replays reproduced after relocation. The local no-key CI run collected its evidence and exercised both recorded repair arms. |
| Independent verification | The properties proved, the covers were reached, and a candidate that passed directed simulation was rejected by a replayable formal witness. UVM reproduced the clean and injected outcomes. |
| Rasterion subsystem | Seeds 7 and 42 located the first wrong SDRAM address and traced the shifted word to the pixel FIFO. [Tang Nano 20K captures](BOARD.md) matched both seed-42 simulations for all 38 cycles with a synthesized controller model. |
| LinkForge consumer | The real private wrapper passed and the injected readback fault reproduced with the upstream mock backend. Actual dot8 RTL and its bit-exact export remain pending. |
| Held-out evaluation | Measured detection and recorded repair paths are available. The live arm comparison is blocked by the provider account's HTTP 402 response. |
