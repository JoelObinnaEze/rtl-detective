# GitHub Pages frontend and Render backend

The [public demo](https://joelobinnaeze.github.io/rtl-detective/) runs the trace explorer from GitHub Pages. The recordings, waveform controls, event descriptions, signal inspector and CSV export all work with Render asleep. Selecting **Run verification** opens the static case selector and requests health from the [Render service](https://rtl-detective.onrender.com/). A simulator cold start can take a minute. Retry only the connection if it fails. The browser never retries a simulation submission automatically.

## Publishing the frontend

The repository uses GitHub Actions as its Pages source. After tests pass on a push to `main`, CI runs `python3 -S -m backend.pages` and uploads only `artifacts/pages`. The deploy job uses the `github-pages` environment. For a local build, run the same command in a checkout with no existing `artifacts/pages` directory. The build reads the two pinned UART files and the public example fields. No provider configuration, user runs or arbitrary repository files are published.

The Render API accepts browser requests from the exact origin `https://joelobinnaeze.github.io`. CORS applies to the entire origin, including other Pages projects under that hostname. It grants no credentialed access and does not authenticate API clients. The static page connects only to its own origin and `https://rtl-detective.onrender.com`. If either domain changes, update the origin in `backend/api.py`, the service URL in `backend/pages.py` and the deployment tests. Deploy API changes to Render separately from Pages. The same-origin Render and localhost interfaces remain available for direct use.

The judge build uses the included `Dockerfile` and `render.yaml` on Render's free web-service tier. It matches the application's one-worker SQLite architecture and keeps hosting separate from the Nebius inference budget. The manual Linux VM path below remains the rollback option.

## Render judge deployment

1. Publish the repository and create a Render Blueprint from its public GitHub URL.
2. Keep the Blueprint's `free` plan and enter `NEBIUS_API_KEY` only in Render's secret prompt.
3. Wait for `/api/health` to pass, then open the assigned `onrender.com` URL.
4. Open the trace explorer and check the transition from cycle 6 to 10. In **Run verification**, leave AI repair unchecked. Run `case-005` for a pass and `case-001` for a mismatch. Opt into repair separately when validating the live model path.

### Memory and CPU budget

On GitHub Pages the viewer reads `./rasterion.json`. Direct Render and localhost visits use `/api/captures/rasterion` with the same decoder. The browser draws the waveform, compares signals and exports CSV without starting any simulation.

Docker builds and validates the ten default Verilator executables once, serially. The image retains the executables in `/opt/rtl-examples`. The worker only uses an executable when the RTL, generated testbench and Verilator version match its digest. It runs each simulation anew and compares fresh observations. A different testbench, custom parameters or a changed candidate can require runtime compilation. Keep one worker and one queued or active run on the free tier. Uploaded RTL still requires the isolated Docker worker.

For a constrained local smoke test, build the image and run the command below. Exercise both contracts, then inspect `docker exec rtl-budget cat /sys/fs/cgroup/memory.peak` and `memory.events` on a cgroup v2 Docker host. These measurements cover the local container. Render workloads and custom compilations can differ.

```sh
docker build -t rtl-investigator .
docker run --rm --name rtl-budget --memory=512m --memory-swap=512m --cpus=0.1 -e MAX_PENDING_RUNS=1 -e SIMULATION_TIMEOUT_SECONDS=120 -p 127.0.0.1:10000:10000 rtl-investigator
```

The container includes Verilator 5.050, binds FastAPI to Render's `PORT`, and allows one queued/active run. Render's free filesystem is ephemeral and can cold-start after 15 idle minutes, so proof bundles should be downloaded before a restart. Because the hosted container has no Docker socket, the trusted bundled examples run locally while pasted RTL stays disabled; that preserves the isolation boundary instead of executing public uploads in the web-service process.

## Manual Linux VM fallback

### Host requirements

- Python 3.11+
- Docker Engine with access to `verilator/verilator:v5.050`
- HTTPS reverse proxy such as Caddy or Nginx
- A non-root service account with write access only to the checkout's `artifacts/` directory

## Install

```bash
git clone https://github.com/JoelObinnaEze/rtl-detective.git
cd rtl-detective
python3 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.lock
docker pull verilator/verilator:v5.050
.venv/bin/python -m pytest -q
```

Configure secrets in the service manager or host secret store, never in Git:

```text
# Set NEBIUS_API_KEY separately in the host secret store.
NEBIUS_BASE_URL=https://api.tokenfactory.nebius.com/v1/
NEBIUS_MODEL_ID=nvidia/nemotron-3-super-120b-a12b
NEBIUS_MAX_RETRIES=0
NEBIUS_MAX_OUTPUT_TOKENS=1536
MAX_PATCH_ATTEMPTS=1
SIMULATION_TIMEOUT_SECONDS=30
MAX_PENDING_RUNS=4
ARTIFACTS_DIRECTORY=/srv/rtl-detective/artifacts
```

Start the app on loopback and terminate TLS at the reverse proxy:

```bash
.venv/bin/python -m backend.cli serve --host 127.0.0.1 --port 8000
```

Proxy the public origin to `127.0.0.1:8000`, preserving streaming responses. Apply an edge request and body-size limit to `POST /api/runs`; the app intentionally has no multi-tenant account system. Its in-process queue rejects work beyond `MAX_PENDING_RUNS`, but that is not a distributed rate limiter. Keep the process at one instance because run state and SQLite artifacts are local.

For Nginx, define `limit_req_zone $binary_remote_addr zone=rtl_runs:10m rate=2r/m;` in the `http` block, then apply `limit_req zone=rtl_runs burst=1 nodelay;` and `client_max_body_size 300k;` in the exact `location = /api/runs` block. Disable proxy buffering for `/api/runs/` so server-sent events reach the browser immediately.

## Acceptance checks

1. `GET https://<PUBLIC_HOST>/api/health` returns `status: ok`, `repairReady: true`, `configured: true`, the configured queue bound (`1` on Render), and `nvidia/nemotron-3-super-120b-a12b`. It must never return the API key.
2. Run `case-005`; it should pass the baseline without an AI call.
3. Run `case-001` without repair. At cycle 7 the expected count is 2 and the observed count is 1. For provider tests, check the repair option explicitly. A configured key alone cannot confirm billing or model access.
4. Download `report.md`, `report.json`, and `artifact-bundle.zip` from the completed run.
5. Check the mobile layout at 320 px and desktop layout at 1440 px, browser console, SSE progress, and HTTPS certificate.
6. Confirm the Docker worker has no network, a read-only root filesystem, dropped capabilities, a non-root UID, and the configured resource limits.

## Cost and abuse controls

- The default repair uses at most one investigation request and one patch request, with no provider retries.
- Correct examples make no model request.
- The app admits at most four active or queued runs by default; rate-limit new runs at the reverse proxy and monitor Token Factory usage during judging.
- Keep only the required judge window online. The official rules require free access through December 15, 2026; do not disable the demo earlier.
- Rotate the API key immediately if it appears in logs, a recording, or repository history.

## Operations and rollback

- Monitor `/api/health`, queue-full responses, process restarts, disk use under `artifacts/`, Docker failures, and Token Factory spend. Restart recovery marks any abandoned nonterminal run as interrupted and writes a failure proof bundle.
- Back up any proof bundle you plan to cite before pruning old run directories.
- Deploy by immutable Git commit. Roll back by checking out the previous verified commit and restarting the service; do not reuse partially written run directories.
