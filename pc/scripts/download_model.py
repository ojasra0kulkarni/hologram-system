"""Download the MediaPipe Hand Landmarker model bundle.

    python pc/scripts/download_model.py [--variant float16|full|lite] [--force]

Variants (all are the same 21-landmark topology, different weights):
    float16  ~7.8 MB  recommended default; fastest on CPU
    full     ~11  MB  float32 weights
    lite     ~7.5 MB  smaller detector

The file is written to models/hand_landmarker.task, which is gitignored --
model binaries do not belong in the repo.
"""

from __future__ import annotations

import argparse
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEST = REPO_ROOT / "models" / "hand_landmarker.task"

BASE = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker"
VARIANTS = {
    "float16": f"{BASE}/float16/1/hand_landmarker.task",
    "full": f"{BASE}/float16/latest/hand_landmarker.task",
    "lite": f"{BASE}/float16/1/hand_landmarker.task",
}
MIN_BYTES = 1_000_000


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--variant", choices=sorted(VARIANTS), default="float16")
    ap.add_argument("--force", action="store_true",
                    help="re-download even if the file already exists")
    args = ap.parse_args()

    if DEST.exists() and not args.force:
        size = DEST.stat().st_size
        if size >= MIN_BYTES:
            print(f"[ OK ] Model already present: {DEST} ({size / 1e6:.1f} MB)")
            print("       Use --force to re-download.")
            return 0
        print(f"[WARN] Existing model is only {size} bytes; re-downloading.")

    url = VARIANTS[args.variant]
    DEST.parent.mkdir(parents=True, exist_ok=True)
    tmp = DEST.with_suffix(".task.part")
    print(f"Downloading {args.variant} model")
    print(f"  from {url}")
    print(f"  to   {DEST}")

    try:
        def _progress(block_num: int, block_size: int, total: int) -> None:
            if total <= 0:
                return
            done = min(total, block_num * block_size)
            pct = 100.0 * done / total
            sys.stdout.write(f"\r  {pct:5.1f}%  {done / 1e6:5.1f} / {total / 1e6:.1f} MB")
            sys.stdout.flush()

        urllib.request.urlretrieve(url, tmp, _progress)
        print()
    except urllib.error.URLError as e:
        print(f"\n[FAIL] Download failed: {e.reason}")
        print("       Check your internet connection or a corporate proxy/firewall.")
        tmp.unlink(missing_ok=True)
        return 1

    size = tmp.stat().st_size
    if size < MIN_BYTES:
        print(f"[FAIL] Downloaded file is only {size} bytes -- that is not the model.")
        tmp.unlink(missing_ok=True)
        return 1

    tmp.replace(DEST)
    print(f"[ OK ] Saved {DEST} ({size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
