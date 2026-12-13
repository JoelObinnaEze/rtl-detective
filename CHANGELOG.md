# Changelog

## 2026-12-12 — GitHub Pages

- Published the trace explorer, saved FPGA captures and example catalog as static files so visitors can investigate the first mismatch while Render sleeps.
- Routed live verification, event streams and downloads to Render. Added a startup message and retry control for the backend connection.

## 2026-12-12 — Interactive workbench

- Added a browser-based waveform viewer, cycle comparison, trace events and CSV export using the recorded FPGA data.
- Made AI repair opt-in in the browser so users can inspect failing simulations without inference. Existing API clients keep their previous defaults.
- Moved compilation of the ten default examples into the Docker build to reduce memory use and startup time for each simulation.

## 2026-12-12 — Rasterion verification

- Added a clocked arbiter scoreboard, functional coverage, stimulus reduction and replay to isolate the first incorrect transaction.
- Added a UVM comparison, formal properties and a solver counterexample that replays in Verilator.
- Published two Tang Nano 20K captures alongside the read-path diagnosis so the comparison can run in CI without a board.
- Documented the held-out detection results and the limits of the recorded repair exercise. The live comparison remains blocked by provider billing.
- Reorganized the README around the measured results and moved the original repair workbench guide to [its own page](docs/WORKBENCH.md). CI archives omit intermediate compiler files to keep the evidence easy to download.

## [0.1.0] - 2026-10-15

### Added

- Canonical FIFO oracle, deterministic/random verification, Verilator VCD pipeline, six-case benchmark, bounded Nebius repair loop, isolated worker policy, CLI/API/web UI, persistent events, and downloadable reports.
- Contract-pack architecture and a canonical round-robin arbiter pack with its own oracle, directed/random transactions, four-case benchmark, CLI/API selection, trace evidence, and dark-theme web controls.
- A schema-versioned proof record with deterministic claims, run limits, source and locked-asset integrity hashes, exact executed investigation stimuli, provider telemetry, candidate disposition, and separate reproducer/regression evidence.
- Portable JSON, Markdown, and ZIP proof artifacts with an explicit artifact manifest, externalized simulator logs, and a sanitized fallback report for unexpected orchestrator failures.
- A judge-facing verification gate panel, provider/model evidence, health endpoint, evaluation record, deployment runbook, Devpost copy, and three-minute demo script.

### Changed

- Refined the dark verification workspace with clearer hierarchy, an explanatory signal pipeline, responsive result panels, and precise reduced-motion-aware interaction feedback.
- Generalized the verification, repair, report, and artifact workflow while keeping the FIFO API and CLI defaults backward compatible.
- Made successful repair claims depend on passing the replayed reproducer, the full locked regression suite, and locked-asset integrity rather than model output.
- Capped live inference at one repair attempt with zero provider retries by default, disabled Nemotron reasoning tokens for schema-only calls, and made Nemotron return structured source lines while the host generates the canonical diff.
- Added a verified default Nemotron model, bounded the in-process run queue, and exposed non-secret provider, upload-worker, and queue readiness to the judge UI.

### Fixed

- Stream FastAPI events from a native async generator, mask generated RTL literals to `DATA_WIDTH`, and give the isolated Verilator worker a practical bounded file limit with compiler caching disabled.
- Publish terminal run status only after artifacts and the evidence-backed verdict are persisted, preventing the UI from racing to a generic completion label.
- Resolve contract-aware CLI defaults, apply bundled manifest parameters when omitted, reject empty source selectors, and block DUT simulation I/O or control tasks from corrupting evidence.
- Encode untrusted provider metadata in Markdown reports, redact provider exception details from persisted evidence, and update pytest to 9.0.3 for the temporary-directory security fix.
- Replay the exact baseline transaction prefix when model-proposed stimulus passes without reproducing the known failure, preserving an honest trace instead of requesting another model response.
- Reject candidate patches that alter the original module header, including parameter defaults and ports.
- Force candidate diffs to apply within their isolated workspace instead of inheriting a parent Git worktree, preventing a successful no-op on nested artifact paths.
- Reject lookalike Nebius hostnames before attaching credentials, validate worker limits at startup, log orchestrator failures, and close interrupted runs with terminal proof after a restart.
- Recover the browser from event-stream or final-result fetch failures with an explicit refresh action instead of leaving controls stuck.
- Use Starlette's supported `httpx2` test transport, removing the deprecated fallback warning from the judge test suite.
- Close every SQLite connection deterministically and treat all test warnings as failures.
- Restore the original locked module header before generating a model candidate's canonical diff, preventing runtime parameter specialization without weakening the direct patch guard.
- Include the benchmark corpus and web interface in built wheels so the installed CLI works outside a source checkout.

