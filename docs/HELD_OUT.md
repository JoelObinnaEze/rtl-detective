# Held-out Rasterion benchmark

## Question and corpus

The benchmark asks whether a reduced stimulus and structured first-mismatch evidence improve repairs over simulator logs for the same eligible RTL defect. The [frozen corpus](../benchmark/manifests/held-out-v1.json) pins the Rasterion source and each derived fixture by SHA-256. It was committed as `b263c3a` before measurement. The public watermark demonstration belongs to development. Evaluation contains one clean control and four distinct injected families covering slot backpressure, refresh ordering, read payload width, and scanout service. All cases use watermark 4 and write cap 2. The expected first detection stage and checker are in the manifest.

All evaluation defects are test-only edits to the pinned Rasterion design. The underlying design and development demonstration are public, so prior model exposure is possible. The resulting rates describe this small corpus. The historical [legacy evaluation](EVALUATION.md) has different test units and denominators.

## Detection and repair arms

Detection compares directed traffic, directed plus seeded traffic, and the same simulation followed by formal checks. Each arm inherits a previous detection. BMC runs at depth 12 only when simulation leaves a case undetected. Coverage or simulator failures remain separate from a detected defect. The selected formal properties are in the [formal test plan](FORMAL.md).

The repair experiment includes cases with a functional mismatch under the original screening simulation. The formal-only sentinel case is reported in detection and exercised in the independent witness demonstration. The two repair arms use the same public DUT text, provider model, prompt instructions, one proposal per trial, zero retries, 3,072 maximum output tokens, and a 2,600-byte evidence budget. Raw evidence comes from Verilator stdout and stderr. Structured evidence contains the reduced legal cycles, first failure signature, and expected and observed transaction window. Both use the same simulator to screen the proposal against the reduced replay and the screening suite. The suite and all acceptance checks stay host-controlled. Reported token usage is the provider's measured usage, and evidence truncation is measured in UTF-8 bytes.

An accepted proposal preserves the pinned module header and locked assets and must pass independent traffic generated with disjoint, frozen seeds. The independent stimuli are absent from the repair prompts. The same adjudication gate applies to both arms. The run reports compile failures, timeouts, missing checks, and provider errors separately. `candidate_passed_independent_tests` is a simulation result for the listed suite. It carries no formal proof claim. Provider-generated source runs only in the restricted Docker worker. The no-key mode uses a recorded fixture with a trusted pinned response and exercises the same patch, screen, and adjudication paths. That mode supplies an integration check rather than a model performance result.

## Run and read the results

```sh
python -m backend.held_out --mode detection --artifacts artifacts/held-out-detection
python -m backend.held_out --mode recorded --artifacts artifacts/held-out-recorded
python -m backend.held_out --mode live --repeats 2 --artifacts artifacts/held-out-live
```

The detection and live runs use the formal toolchain from [the formal setup](FORMAL.md). Recorded mode needs Verilator and Python dependencies. Live mode also uses the configured Nebius model and the Docker worker. `results.json` records per-case detection status, simulator versions, repair decisions, token use, provider latency, reduction runtime, and end-to-end runtime. The [result schema](../benchmark/manifests/held-out-results-v1.schema.json) describes the fields. False accepts use as denominator the screening passes with completed independent adjudication. Missing billing measurements use `null`.

## Measured results

| Detection arm | Defects found | False alarms |
|---|---:|---:|
| Directed | 2/4 | 0/1 |
| Directed and seeded | 3/4 | 0/1 |
| Directed, seeded, and formal | 4/4 | 0/1 |

The directed checks found slot backpressure and refresh-ordering faults. Seeded tests found read-length truncation, and the formal check found the disabled scanout service at level `65535`. The three simulation reproducers retained 16 of 114 original cycles (14.0%) after 202.182 seconds of reduction. All three reduced replays reproduced the original signature. [Detection-only result](../benchmark/examples/held-out-detection.json)

The live run requested two paired trials per eligible defect using `nvidia/nemotron-3-super-120b-a12b`. Nebius returned HTTP 402 for all 12 requests. Each arm therefore had six provider failures, zero proposals, and zero completed adjudications. One already-blocked trial also recorded a local asset-lock change. The run yielded zero complete provider pairs, so live repair rates and false-accept rates are unavailable. The provider returned no usage or cost measurements. [Sanitized blocked-run record](../benchmark/examples/held-out-live-blocked.json)

The recorded CI exercise had one screening pass and one independent pass per arm, with zero provider calls. This verified the compare-and-judge flow with the same canned candidate. [Recorded-run result](../benchmark/examples/held-out-recorded.json)
