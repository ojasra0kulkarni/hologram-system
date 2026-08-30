"""Start the hologram system: pipeline + web server.

    python pc\\scripts\\serve.py
    python pc\\scripts\\serve.py --port 8080 --no-camera

Prints the LAN address to open on the iPhone.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import web

from hologram_pc.config import load_config
from hologram_pc.pipeline import Pipeline
from hologram_pc.server.app import build_app, local_ip
from hologram_pc.vision.camera import CameraError
from hologram_pc.vision.hand_landmarker import LandmarkerError


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--host", default=None)
    ap.add_argument("--camera-index", type=int, default=None)
    ap.add_argument("--backend", choices=["dshow", "msmf", "any"], default=None)
    ap.add_argument("--no-camera", action="store_true",
                    help="serve the client without starting the vision pipeline")
    args = ap.parse_args()

    overrides = {}
    if args.port or args.host:
        overrides["network"] = {}
        if args.port:
            overrides["network"]["port"] = args.port
        if args.host:
            overrides["network"]["host"] = args.host
    if args.camera_index is not None or args.backend:
        overrides["camera"] = {}
        if args.camera_index is not None:
            overrides["camera"]["index"] = args.camera_index
        if args.backend:
            overrides["camera"]["backend"] = args.backend

    cfg = load_config(overrides)
    logging.basicConfig(
        level=getattr(logging, cfg.diagnostics.log_level.upper(), logging.INFO),
        format="%(levelname)-7s %(name)s: %(message)s")

    pipeline = Pipeline(cfg)
    if not args.no_camera:
        try:
            pipeline.start()
        except LandmarkerError as e:
            print(f"\n[FAIL] {e}\n", file=sys.stderr)
            return 2
        except CameraError as e:
            print(f"\n[FAIL] {e}\n", file=sys.stderr)
            print("       Start without the camera using --no-camera to test "
                  "the client bundle alone.\n", file=sys.stderr)
            return 3

    app = build_app(cfg, pipeline)
    ip = local_ip()
    port = cfg.network.port

    print()
    print("=" * 62)
    print(" HOLOGRAM SYSTEM")
    print("=" * 62)
    print(f"  PC development UI :  http://localhost:{port}/")
    print(f"  iPhone hologram   :  http://{ip}:{port}/?mode=hologram")
    print()
    print("  On the iPhone:")
    print("   1. Join the same Wi-Fi network as this PC.")
    print(f"   2. Open Safari and go to  http://{ip}:{port}/")
    print("   3. Tap ENTER HOLOGRAM MODE.")
    print("   4. Place the phone under the pyramid, face up.")
    print()
    if not (Path(cfg.network.resolved_client_dist()) / "index.html").exists():
        print("  [WARN] Client bundle not built yet. Run:")
        print("           cd client && npm install && npm run build")
        print()
    print("  Ctrl+C to stop.")
    print("=" * 62)
    print()

    try:
        web.run_app(app, host=cfg.network.host, port=port,
                    print=lambda *_a, **_k: None, access_log=None)
    except OSError as e:
        print(f"\n[FAIL] Could not bind {cfg.network.host}:{port} -- {e}")
        print("       Another process may be using the port. Try --port 8081.")
        return 4
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
