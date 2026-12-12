# Consumer regressions

## Rasterion read path

The integrated case starts with Rasterion's `sim/framebuffer_read_path.f` and its upstream bench at `6c326ffa6f8ea3d423ebe5f2a2eacbd335ca2d58`. The pinned inputs include the read prefetcher, write queue, arbiter, SDRAM pixel adapter, and FIFO. The runner verifies every source hash. The upstream bench and the instrumented clean run both passed.

```sh
python -m backend.verification.subsystem --seed 42 --artifacts artifacts/read-path-42
python -m backend.verification.subsystem --seed 7 --artifacts artifacts/read-path-7
python -m backend.verification.subsystem --replay artifacts/read-path-42/fault/replay.json --artifacts artifacts/read-path-replay
```

The saved seed controls controller acknowledgment delay, spacing between read beats, and renderer command gaps. A test-only refresh sink accepts refresh transactions at the arbiter boundary. The production adapter accepts read and write transactions, and Rasterion's production core ties the refresh source inactive. The instrumented harness drives refresh, scanout, and renderer simultaneously and records stalls and low-water contention.

At cycle 4, the prefetcher's request for pixel address `100` was accepted. At cycle 5, the arbiter delivered the same request to the adapter. At cycle 6, the mutated adapter emitted SDRAM word address `51` instead of `50`. The controller model read its requested address and at cycle 10 the pixel FIFO got `0xA003A002` instead of `0xA001A000`. The regression completed both read bursts and all three writes. Both seeds identified the same earliest incorrect boundary and downstream symptom. The moved seed-42 bundle replayed the mismatch. [Seed-42 transaction window](../benchmark/examples/rasterion-subsystem-summary.json)

The injected fault increments read addresses by one word. [Tang Nano 20K recordings](BOARD.md) matched all 38 cycles of both seed-42 simulations, including the shifted RGB565 words. The FPGA used a synthesized controller model. The [Rasterion bring-up record](https://github.com/JoelObinnaEze/rasterion/blob/6c326ffa6f8ea3d423ebe5f2a2eacbd335ca2d58/docs/bringup.md) describes an underflow LED on earlier scanout candidates and successful color bars on a later revision. The exact historical stimulus remains unavailable.

## LinkForge MMIO

The private validation exercised the real MMIO wrapper from an authorized pinned branch with its upstream synthetic dot8 backend and mock golden vectors. The clean run covered reset, command completion and result, back-to-back requests, busy staging, invalid command, deadline, timeout, and retry. A test-only alteration to the wrapper's result path was rejected by the same readback checker. The private report retains the implementation revision, WB-ABI-1 hash, output, and waveforms. The checked-out branches contain the mock backend and mock vectors. Integration with the actual dot8 RTL and bit-exact model export remains pending until those inputs are available.

The public command/result fixture uses a synthetic interface and arithmetic. `backend.verification.consumer.execute` takes explicitly trusted source bytes, a file list and top, and produces source hashes, transcripts, and an optional waveform. The synthetic test exercises reset, a command arriving while busy, the following accepted command, reset while busy, and readback. It detects a test-only increment at result readback. The runner uses the same multi-file Verilator seam as the subsystem and UVM flows.

```sh
python -m backend.verification.consumer --artifacts artifacts/synthetic-mmio
python -m backend.verification.consumer --replay artifacts/synthetic-mmio/fault/replay.json --artifacts artifacts/synthetic-mmio-replay
```
