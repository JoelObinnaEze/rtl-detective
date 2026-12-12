# Rasterion independent verification

## Toolchain and commands

Formal verification uses the Linux x64 OSS CAD Suite dated `2026-07-01`. The archive SHA-256 is `bc9799358a843e854f60ebbee1834573a9f7db9c1dcbed3ea7a32a36520612dc`. The archived tools reported SBY `v0.66-4-gd3e72d2`, Yosys `0.66+181` (`afe6b18f2`), and Z3 `4.15.5`. The normal Windows run used Verilator `5.050` to screen and replay. [Pinned OSS CAD Suite release](https://github.com/YosysHQ/oss-cad-suite-build/releases/tag/2026-07-01)

On Linux, add the extracted suite's `bin` directory to `PATH` and install the Python dependencies from `requirements.lock`. On Windows, set `RTL_FORMAL_WSL_BIN` to the extracted suite's absolute Linux `bin` path in the Ubuntu WSL distribution. The Python driver runs the solver in WSL and leaves the standard Verilator runner on Windows. Use a drive-backed workspace that both environments can read.

```sh
python -m backend.verification.formal --artifacts artifacts/rasterion-formal
python -m backend.verification.formal --replay artifacts/rasterion-formal/witness-stimulus.json --artifacts artifacts/formal-replay
```

The `bounded` task uses SMTBMC/Z3 at depth 12, the `prove` task uses ABC PDR, and `cover` seeks each cover statement within 12 steps. A BMC pass, unbounded proof, and reached cover have separate verdicts. An assertion counterexample is a rejection. Unknown, timeout, tool failure, or an unreached required cover leaves the fixture inconclusive. [SymbiYosys modes and result options](https://symbiyosys.readthedocs.io/en/latest/reference.html)

## Properties and assumptions

The harness instantiates Rasterion's pinned arbiter with watermark `4` and write cap `2`.

| Property | Scope |
|---|---|
| `stalled_payload` | Retain the registered valid bit, operation, address, write data, and read length after an occupied, stalled edge outside reset. |
| `one_source` | At most one accepted source on each active edge. |
| `no_stalled_acceptance` | A stalled occupied register cannot accept a source. |
| `scanout_service` | With scanout pending and refresh inactive, the third available selection opportunity must accept scanout after two missed opportunities. |

Reset occupies the first edge and keeps all sources idle. After reset, a source holds its valid bit and payload until acceptance. A scanout producer may present a new request after an acceptance. The monitor counts only cycles with a free slot or a consuming receiver, a pending scanout request, and no refresh request. It restarts the service window when scanout is accepted, the request is absent, or a refresh is accepted. The receiver may stall indefinitely, and refresh may continue to take priority. Service is therefore expressed in selection opportunities. Cover statements reach a stall, read/write contention, and a read accepted at the write cap while a write also waits.

## Measured independent rejection

The clean DUT passed BMC, proved all four properties with ABC PDR, and reached all three covers. A test-only candidate ignores the write cap at FIFO level `65535`. It passed the normal 14-cycle screening because that traffic only exercises levels around the watermark. SMTBMC found `scanout_service` failing at step 4. The Verilator replay accepted renderer mask `2` at cycle 3, when the scoreboard expected scanout mask `1`. The overall candidate verdict was `rejected`.

Each SMT witness state supplies the inputs before the next sampled edge. The translator keeps the initial reset and reads top-level inputs from the solver VCD through the state that enables `scanout_service` and fails its acceptance predicate. This discards the follow-on state and empty clock tick emitted by the solver. The replay checks source identity, stimulus hash, and source stability before driving those four cycles. `report.json` identifies both waveforms, the mutation diff, and the transaction window.

The test candidate makes one exception to the write cap. The directed test never reaches that FIFO level.

```diff
-                         int'(consecutive_writes) >= MAX_CONSECUTIVE_WRITES);
+                         (int'(consecutive_writes) >= MAX_CONSECUTIVE_WRITES && read_fifo_level != 16'hffff));
```

Replay the [four solver inputs](../benchmark/examples/rasterion-formal-witness.json) with Verilator alone, or inspect the [recorded simulation waveform](../benchmark/examples/rasterion-formal-witness.vcd).

```sh
python -m backend.verification.formal --replay benchmark/examples/rasterion-formal-witness.json --artifacts artifacts/formal-witness
```

## UVM replay

The UVM environment runs on Verilator `5.050` and CHIPS Alliance UVM 2020.3.1 for Verilator at commit `656f20d087370a7c742e00188d20bbf30fa95339`. It uses a cycle item, replay sequencer, virtual-interface driver and monitor, analysis port, scoreboard, and functional coverpoints. The driver consumes the exact 14 cycles used for the lightweight stress regression. Coverage bins correspond to the [arbiter test plan](RASTERION.md). [CHIPS Alliance UVM library](https://github.com/chipsalliance/uvm-verilator/tree/656f20d087370a7c742e00188d20bbf30fa95339)

```sh
git clone https://github.com/chipsalliance/uvm-verilator.git uvm-verilator
git -C uvm-verilator checkout --detach 656f20d087370a7c742e00188d20bbf30fa95339
python -m backend.verification.uvm --uvm-checkout uvm-verilator --artifacts artifacts/rasterion-uvm
```

The clean UVM run observed all 14 cycles, hit the 13 required named bins, and reported zero errors. The injected watermark DUT raised the expected `watermark_equal_acceptance` error at cycle 2 with masks `2` and `1`, matching the lightweight checker. The artifact directory holds the two transcripts, VCDs, stimulus file, and [versioned results](../benchmark/examples/rasterion-uvm-summary.json). UVM installation is optional for the core CLI, CI smoke, and offline replay.
