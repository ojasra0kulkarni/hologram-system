"""Environment diagnostic. Run this first, and whenever something breaks.

Checks, in order, the things that actually go wrong on Windows:
  1. Python version vs MediaPipe wheel availability
  2. mediapipe / opencv / numpy import + versions
  3. the hand_landmarker.task model file
  4. which camera indices and backends actually deliver frames
  5. whether the GPU delegate can be constructed on this machine

Exit code is 0 if everything required for Phase 1 is present.

    python pc/scripts/check_env.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

OK = "[ OK ]"
WARN = "[WARN]"
FAIL = "[FAIL]"

failures: list[str] = []
warnings: list[str] = []


def report(status: str, label: str, detail: str = "") -> None:
    line = f"{status} {label}"
    if detail:
        line += f"\n        {detail}"
    print(line)
    if status == FAIL:
        failures.append(label)
    elif status == WARN:
        warnings.append(label)


def section(title: str) -> None:
    print(f"\n--- {title} " + "-" * max(0, 56 - len(title)))


def main() -> int:
    print("=" * 64)
    print(" hologram-system :: Phase 1 environment check")
    print("=" * 64)

    # ------------------------------------------------------ 1. python
    section("Python")
    v = sys.version_info
    print(f"       {sys.version.splitlines()[0]}")
    print(f"       {sys.executable}")
    if (3, 9) <= (v.major, v.minor) <= (3, 12):
        report(OK, f"Python {v.major}.{v.minor} is a supported MediaPipe target")
    else:
        report(
            FAIL,
            f"Python {v.major}.{v.minor} has no MediaPipe wheels",
            "MediaPipe publishes wheels for CPython 3.9-3.12. Recreate the venv "
            "with Python 3.11:  py -3.11 -m venv .venv",
        )

    # ------------------------------------------------- 2. dependencies
    section("Dependencies")
    try:
        import numpy
        report(OK, f"numpy {numpy.__version__}")
    except Exception as e:                                   # noqa: BLE001
        report(FAIL, "numpy import failed", str(e))
    try:
        import cv2
        report(OK, f"opencv {cv2.__version__}")
    except Exception as e:                                   # noqa: BLE001
        report(FAIL, "opencv import failed", str(e))
        return _finish()
    try:
        import mediapipe as mp
        report(OK, f"mediapipe {mp.__version__}")
    except Exception as e:                                   # noqa: BLE001
        report(FAIL, "mediapipe import failed",
               f"{e}\n        pip install mediapipe==1.0.1")
        return _finish()

    # -------------------------------------------------------- 3. model
    section("MediaPipe model")
    from hologram_pc.config import load_config
    cfg = load_config()
    model = cfg.mediapipe.resolved_model_path()
    if not model.exists():
        report(FAIL, f"model missing: {model}",
               "Run:  python pc/scripts/download_model.py")
    elif model.stat().st_size < 1_000_000:
        report(FAIL, f"model truncated ({model.stat().st_size} bytes)",
               "Delete it and re-run pc/scripts/download_model.py")
    else:
        report(OK, f"hand_landmarker.task ({model.stat().st_size / 1e6:.1f} MB)",
               str(model))

    # ------------------------------------------------------ 4. cameras
    section("Cameras")
    import cv2
    backends = [("dshow", cv2.CAP_DSHOW), ("msmf", cv2.CAP_MSMF)]
    working: list[tuple[str, int]] = []
    for bname, bid in backends:
        for idx in range(3):
            cap = cv2.VideoCapture(idx, bid)
            if not cap.isOpened():
                cap.release()
                continue
            t0 = time.perf_counter()
            ok, frame = cap.read()
            dt = time.perf_counter() - t0
            if ok and frame is not None:
                w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                fps = cap.get(cv2.CAP_PROP_FPS)
                print(f"       {bname:5s} index {idx}: {w}x{h} @{fps:.0f}fps "
                      f"(first read {dt * 1000:.0f} ms)")
                working.append((bname, idx))
            cap.release()
    if working:
        report(OK, f"{len(working)} working camera/backend combination(s)")
        if (cfg.camera.backend, cfg.camera.index) not in working:
            report(WARN,
                   f"configured camera ({cfg.camera.backend} index "
                   f"{cfg.camera.index}) is not in the working list",
                   "Edit pc/config/local.json to pick one of the above.")
    else:
        report(FAIL, "no working camera found",
               "Settings > Privacy & security > Camera > allow desktop apps; "
               "and close Teams/Zoom/Camera.")

    # ----------------------------------------------- 5. GPU delegate
    section("MediaPipe delegate")
    if model.exists() and model.stat().st_size >= 1_000_000:
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision as mp_vision
        for name, enum in (("CPU", mp_python.BaseOptions.Delegate.CPU),
                           ("GPU", mp_python.BaseOptions.Delegate.GPU)):
            try:
                lm = mp_vision.HandLandmarker.create_from_options(
                    mp_vision.HandLandmarkerOptions(
                        base_options=mp_python.BaseOptions(
                            model_asset_path=str(model), delegate=enum),
                        running_mode=mp_vision.RunningMode.IMAGE,
                    )
                )
                lm.close()
                report(OK, f"{name} delegate constructs")
            except Exception as e:                            # noqa: BLE001
                msg = str(e).splitlines()[0][:110]
                if name == "GPU":
                    report(WARN, "GPU delegate unavailable (expected on Windows)",
                           f"{msg}\n        MediaPipe ships the GPU delegate for "
                           "Linux/Android only; CPU inference is the supported path here.")
                else:
                    report(FAIL, "CPU delegate failed", msg)

    return _finish()


def _finish() -> int:
    print("\n" + "=" * 64)
    if failures:
        print(f" RESULT: {len(failures)} blocking problem(s):")
        for f in failures:
            print(f"   - {f}")
        print("=" * 64)
        return 1
    if warnings:
        print(f" RESULT: ready, with {len(warnings)} warning(s).")
    else:
        print(" RESULT: all checks passed. Phase 1 is ready to run.")
    print("   Next:  python pc/scripts/phase1_preview.py")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
