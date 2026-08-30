"""PHASE 1 -- webcam capture + MediaPipe hand tracking, with live telemetry.

This is the Phase 1 acceptance test. It exercises the whole vision layer
end to end and prints the latency numbers the rest of the system will be
budgeted against. There is no gesture logic, no 3D, and no networking here;
those are Phases 2, 3 and 5.

    python pc/scripts/phase1_preview.py                 # live window
    python pc/scripts/phase1_preview.py --headless -d 15 # no GUI, prints stats
    python pc/scripts/phase1_preview.py --camera-index 1 --backend msmf

Keys in the live window:
    q / ESC   quit            l  toggle landmark dots
    s         save snapshot   c  toggle skeleton lines
    p         performance mode (drops all overlay drawing)
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2

from hologram_pc.config import load_config
from hologram_pc.diagnostics.metrics import PipelineMetrics
from hologram_pc.vision.camera import CameraError, CameraSource
from hologram_pc.vision.hand_landmarker import HandTracker, LandmarkerError
from hologram_pc.vision.overlay import draw_hands, draw_text_block
from hologram_pc.vision.types import HandLandmarkIndex

log = logging.getLogger("phase1")
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WINDOW = "Phase 1 - hand tracking"


def build_overrides(args) -> dict:
    cam, mp_ = {}, {}
    if args.camera_index is not None:
        cam["index"] = args.camera_index
    if args.backend:
        cam["backend"] = args.backend
    if args.width:
        cam["width"] = args.width
    if args.height:
        cam["height"] = args.height
    if args.no_flip:
        cam["flip_horizontal"] = False
    if args.num_hands:
        mp_["num_hands"] = args.num_hands
    if args.delegate:
        mp_["delegate"] = args.delegate
    out = {}
    if cam:
        out["camera"] = cam
    if mp_:
        out["mediapipe"] = mp_
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headless", action="store_true",
                    help="run without a GUI window (for CI / remote shells)")
    ap.add_argument("-d", "--duration", type=float, default=0.0,
                    help="stop after N seconds (0 = run until quit)")
    ap.add_argument("--camera-index", type=int, default=None)
    ap.add_argument("--backend", choices=["dshow", "msmf", "any"], default=None)
    ap.add_argument("--width", type=int, default=None)
    ap.add_argument("--height", type=int, default=None)
    ap.add_argument("--num-hands", type=int, default=None)
    ap.add_argument("--delegate", choices=["auto", "cpu", "gpu"], default=None)
    ap.add_argument("--no-flip", action="store_true",
                    help="disable the horizontal mirror")
    ap.add_argument("--snapshot", type=str, default=None,
                    help="write the last annotated frame to this path and exit")
    args = ap.parse_args()

    cfg = load_config(build_overrides(args))
    logging.basicConfig(
        level=getattr(logging, cfg.diagnostics.log_level.upper(), logging.INFO),
        format="%(levelname)-7s %(name)s: %(message)s",
    )

    metrics = PipelineMetrics.create(cfg.diagnostics.latency_window)
    perf_mode = cfg.debug.performance_mode
    show_landmarks = cfg.debug.draw_landmarks
    show_connections = cfg.debug.draw_connections

    # ------------------------------------------------------------- start up
    try:
        tracker = HandTracker(cfg.mediapipe)
        tracker.open()
    except LandmarkerError as e:
        print(f"\n[FAIL] {e}\n", file=sys.stderr)
        return 2

    try:
        camera = CameraSource(cfg.camera)
        info = camera.open()
        camera.start()
    except CameraError as e:
        print(f"\n[FAIL] {e}\n", file=sys.stderr)
        tracker.close()
        return 3

    print()
    print("=" * 62)
    print(" PHASE 1 :: camera + MediaPipe hand tracking")
    print("=" * 62)
    print(f"  camera     : index {info.index} via {info.backend}, "
          f"{info.width}x{info.height} @{info.fps:.0f}fps fourcc={info.fourcc or '?'}")
    print(f"  exposure   : {'auto' if cfg.camera.auto_exposure else f'manual {cfg.camera.exposure:g}'}"
          f"{'' if cfg.camera.auto_exposure else '  (manual keeps the sensor at full frame rate)'}")
    print(f"  mirrored   : {cfg.camera.flip_horizontal}")
    print(f"  landmarker : LIVE_STREAM, delegate={tracker.delegate_used}, "
          f"num_hands={cfg.mediapipe.num_hands}")
    print(f"  thresholds : det={cfg.mediapipe.min_hand_detection_confidence} "
          f"pres={cfg.mediapipe.min_hand_presence_confidence} "
          f"track={cfg.mediapipe.min_tracking_confidence}")
    print("=" * 62)
    if args.headless:
        print("  headless mode -- hold your hand in front of the webcam")
    else:
        print("  keys: q/ESC quit | l landmarks | c skeleton | p perf mode | s snapshot")
    print()

    started = time.perf_counter()
    last_report = started
    last_tracking = None
    last_annotated = None
    hud_lines: list = []
    last_hud_ns = 0
    hud_interval_ns = int(1e9 / max(0.5, cfg.diagnostics.stats_hz))
    frames_seen = 0
    frames_with_hands = 0
    max_hands_seen = 0
    exit_code = 0

    try:
        while True:
            loop_t0 = time.perf_counter()

            if camera.fatal_error:
                print(f"\n[FAIL] {camera.fatal_error}", file=sys.stderr)
                exit_code = 4
                break

            frame, is_new = camera.latest()
            if frame is None:
                time.sleep(0.002)
                continue

            if is_new:
                metrics.capture_fps.tick()
                frames_seen += 1
                tracker.submit(frame.image, frame.seq, frame.capture_ns)

            tracking, tracking_is_new = tracker.latest()
            if tracking_is_new and tracking is not None:
                last_tracking = tracking
                metrics.inference_fps.tick()
                metrics.cv_latency_ms.add(tracking.stamps.inference_ms)
                metrics.capture_to_result_ms.add(tracking.stamps.capture_to_result_ms)
                if tracking.num_hands:
                    frames_with_hands += 1
                    max_hands_seen = max(max_hands_seen, tracking.num_hands)

            # ------------------------------------------------------ display
            # Only rebuild the canvas when there is actually something new to
            # show. Redrawing on every iteration burns ~15 ms per loop and
            # delays the next latest() poll, which inflates measured
            # capture->hands latency for no visual benefit.
            should_render = is_new or tracking_is_new
            if (not args.headless or args.snapshot) and should_render:
                canvas = frame.image if perf_mode else frame.image.copy()
                if not perf_mode and last_tracking is not None:
                    draw_hands(
                        canvas, last_tracking.hands,
                        draw_connections=show_connections,
                        draw_landmarks=show_landmarks,
                        draw_handedness=cfg.debug.draw_handedness,
                    )
                    _draw_pinch_markers(canvas, last_tracking)
                if not perf_mode and cfg.debug.draw_stats:
                    # Statistics refresh slower than the control loop, per the
                    # latency rules -- recomputing them at frame rate is pure
                    # overhead and makes the numbers unreadable anyway.
                    now_ns = time.perf_counter_ns()
                    if now_ns - last_hud_ns >= hud_interval_ns:
                        last_hud_ns = now_ns
                        hud_lines = _hud_lines(
                            info, tracker, camera, metrics, last_tracking)
                    draw_text_block(canvas, hud_lines)
                last_annotated = canvas
                if not args.headless:
                    cv2.imshow(WINDOW, canvas)

            if not args.headless and should_render:
                # cv2.waitKey blocks for ~15 ms on the Windows HighGUI backend,
                # so it is called once per rendered frame (30 Hz) rather than
                # once per loop iteration. Calling it every iteration throttles
                # the whole loop to ~64 Hz and adds ~7 ms of average delay to
                # picking up a finished inference.
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    break
                if key == ord("l"):
                    show_landmarks = not show_landmarks
                elif key == ord("c"):
                    show_connections = not show_connections
                elif key == ord("p"):
                    perf_mode = not perf_mode
                    print(f"  performance mode: {'ON' if perf_mode else 'OFF'}")
                elif key == ord("s") and last_annotated is not None:
                    _save(last_annotated, REPO_ROOT / "docs" / "phase1_snapshot.png")
            elif not should_render:
                time.sleep(0.001)

            metrics.loop_fps.tick()
            metrics.loop_ms.add((time.perf_counter() - loop_t0) * 1000.0)

            now = time.perf_counter()
            if args.headless and (now - last_report) >= (1.0 / max(0.5, cfg.diagnostics.stats_hz)) * 5:
                last_report = now
                _print_stats_line(now - started, metrics, tracker, camera, last_tracking)

            if args.duration and (now - started) >= args.duration:
                break

    except KeyboardInterrupt:
        print("\n  interrupted")
    finally:
        camera.close()
        tracker.close()
        if not args.headless:
            cv2.destroyAllWindows()

    if args.snapshot and last_annotated is not None:
        _save(last_annotated, Path(args.snapshot))

    _print_summary(time.perf_counter() - started, metrics, tracker, camera,
                   frames_seen, frames_with_hands, max_hands_seen)
    return exit_code


def _draw_pinch_markers(canvas, tracking) -> None:
    """Draw the thumb-index span. Phase 2 turns this measurement into a gesture;
    here it only makes it visually obvious that fingertips are tracked well."""
    h, w = canvas.shape[:2]
    for hand in tracking.hands:
        thumb = hand.landmarks[HandLandmarkIndex.THUMB_TIP]
        index = hand.landmarks[HandLandmarkIndex.INDEX_TIP]
        p1 = (int(thumb[0] * w), int(thumb[1] * h))
        p2 = (int(index[0] * w), int(index[1] * h))
        cv2.line(canvas, p1, p2, (60, 230, 255), 1, cv2.LINE_AA)
        mid = ((p1[0] + p2[0]) // 2, (p1[1] + p2[1]) // 2)
        dist = float(((thumb[0] - index[0]) ** 2 + (thumb[1] - index[1]) ** 2) ** 0.5)
        cv2.putText(canvas, f"{dist:.3f}", (mid[0] + 6, mid[1] - 6),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(canvas, f"{dist:.3f}", (mid[0] + 6, mid[1] - 6),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (60, 230, 255), 1, cv2.LINE_AA)


def _hud_lines(info, tracker, camera, metrics, tracking) -> list:
    hands_txt = "none"
    if tracking is not None and tracking.num_hands:
        hands_txt = ", ".join(
            f"{h.handedness}({h.handedness_score:.2f})" for h in tracking.hands)
    return [
        f"capture {metrics.capture_fps.rate:5.1f} fps   "
        f"infer {metrics.inference_fps.rate:5.1f} fps   "
        f"loop {metrics.loop_fps.rate:5.1f} fps",
        f"cv latency  {metrics.cv_latency_ms.mean:5.1f} ms avg  "
        f"{metrics.cv_latency_ms.percentile(95):5.1f} p95",
        f"cam->hands  {metrics.capture_to_result_ms.mean:5.1f} ms avg  "
        f"{metrics.capture_to_result_ms.percentile(95):5.1f} p95",
        f"delegate {tracker.delegate_used}   dropped {camera.dropped_frames}   "
        f"in-flight {tracker.in_flight}",
        f"brightness {camera.brightness:5.1f}"
        + ("  << LOW LIGHT, tracking will suffer" if camera.is_low_light else ""),
        f"hands: {hands_txt}",
    ]


def _print_stats_line(elapsed, metrics, tracker, camera, tracking) -> None:
    n = tracking.num_hands if tracking else 0
    print(f"  t={elapsed:5.1f}s  capture {metrics.capture_fps.rate:5.1f}fps  "
          f"infer {metrics.inference_fps.rate:5.1f}fps  "
          f"cv {metrics.cv_latency_ms.mean:5.1f}ms  "
          f"cam->hands {metrics.capture_to_result_ms.mean:5.1f}ms  "
          f"hands={n}  dropped={camera.dropped_frames}")


def _save(image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), image)
    print(f"  saved {path}")


def _print_summary(elapsed, metrics, tracker, camera,
                   frames_seen, frames_with_hands, max_hands_seen) -> None:
    print()
    print("=" * 62)
    print(" PHASE 1 SUMMARY")
    print("=" * 62)
    print(f"  ran for            {elapsed:.1f} s")
    print(f"  frames captured    {camera.captured_frames}")
    print(f"  frames submitted   {tracker.submitted}")
    print(f"  results returned   {tracker.completed}")
    print(f"  frames dropped     {camera.dropped_frames}  "
          f"(intentional: latest-frame-wins)")
    print(f"  capture rate       {metrics.capture_fps.rate:.1f} fps")
    print(f"  inference rate     {metrics.inference_fps.rate:.1f} fps")
    print(f"  scene brightness   {camera.brightness:.1f} / 255"
          + ("   [LOW LIGHT]" if camera.is_low_light else ""))
    print()
    print(f"  CV latency         {metrics.cv_latency_ms.mean:.1f} ms avg   "
          f"{metrics.cv_latency_ms.percentile(95):.1f} ms p95   "
          f"{metrics.cv_latency_ms.max:.1f} ms max")
    print(f"  capture -> hands   {metrics.capture_to_result_ms.mean:.1f} ms avg   "
          f"{metrics.capture_to_result_ms.percentile(95):.1f} ms p95   "
          f"{metrics.capture_to_result_ms.max:.1f} ms max")
    print(f"  host loop cost     {metrics.loop_ms.mean:.2f} ms avg")
    print()
    detect_pct = (100.0 * frames_with_hands / tracker.completed) if tracker.completed else 0.0
    print(f"  frames with hands  {frames_with_hands}/{tracker.completed} "
          f"({detect_pct:.0f}%)   max hands at once: {max_hands_seen}")
    print("=" * 62)
    if tracker.completed == 0:
        print(" [FAIL] MediaPipe returned no results at all.")
    elif frames_with_hands == 0:
        print(" [WARN] Pipeline ran, but no hand was ever detected.")
        print("        Put a hand in frame, improve lighting, and re-run.")
    else:
        print(" [ OK ] Camera + MediaPipe hand tracking is working.")
    print()


if __name__ == "__main__":
    raise SystemExit(main())
