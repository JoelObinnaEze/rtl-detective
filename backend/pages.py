"""Build a self-contained explorer for the GitHub Pages project URL."""

import json
from hashlib import sha256
from pathlib import Path

from .public_examples import public_examples
from .verification.board import recorded_signals

ROOT = Path(__file__).resolve().parents[1]
RENDER = "https://rtl-detective.onrender.com"


def build(destination: Path) -> None:
    # Publish an explicit allowlist, never the checkout or local run artifacts.
    destination.mkdir(parents=True, exist_ok=False)
    frontend = ROOT / "frontend"
    html = (frontend / "index.html").read_text(encoding="utf-8")
    html = html.replace('<html lang="en">', f'<html lang="en" data-api-origin="{RENDER}">')
    policy = (f"default-src 'self'; connect-src 'self' {RENDER}; object-src 'none'; "
              "base-uri 'none'; form-action 'self'")
    html = html.replace("<head>", f'<head>\n  <meta http-equiv="Content-Security-Policy" content="{policy}">')
    for name in ("app.js", "trace.js", "styles.css", "favicon.svg"):
        data = (frontend / name).read_bytes()
        (destination / name).write_bytes(data)
        html = html.replace(f'"./{name}"', f'"./{name}?v={sha256(data).hexdigest()[:12]}"')
    (destination / "index.html").write_text(html, encoding="utf-8")
    cases = json.loads((ROOT / "benchmark/manifests/cases.json").read_text(encoding="utf-8"))
    for name, payload in (("rasterion", recorded_signals()), ("examples", public_examples(cases))):
        (destination / f"{name}.json").write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    build(ROOT / "artifacts/pages")
