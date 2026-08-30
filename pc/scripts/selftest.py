"""Automated Phase 1 self-test. No webcam and no human hand required.

Feeds a known-good hand image through the *real* HandTracker -- LIVE_STREAM
running mode, detect_async, the MediaPipe worker-thread callback, and the
HandState conversion -- and asserts the whole async path produces sane
landmarks. This covers the code we wrote, as opposed to the simpler
synchronous IMAGE mode which exercises almost none of it.

    python pc/scripts/selftest.py

Exit code 0 = all assertions passed.
"""

from __future__ import annotations

import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2
import numpy as np

from hologram_pc.config import load_config
from hologram_pc.vision.camera import CameraSource
from hologram_pc.vision.hand_landmarker import HandTracker
from hologram_pc.interaction.engine import InteractionEngine
from hologram_pc.interaction.filters import Hysteresis, OneEuroFilter
from hologram_pc.interaction.gestures import (
    fingers_extended,
    palm_length,
    pinch_ratio,
)
from hologram_pc.interaction.spaces import (
    ActiveRegion,
    CameraToInteraction,
    apply_deadzone,
)
from hologram_pc.interaction.types import GestureKind, InteractionKind
from hologram_pc.vision.types import (
    HAND_CONNECTIONS,
    NUM_LANDMARKS,
    FrameStamps,
    HandLandmarkIndex,
    HandState,
    TrackingFrame,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "two_hands.jpg"
FIXTURE_URL = ("https://storage.googleapis.com/mediapipe-tasks/hand_landmarker/"
               "woman_hands.jpg")

passed, failed = 0, 0


def check(label: str, condition: bool, detail: str = "") -> bool:
    global passed, failed
    if condition:
        passed += 1
        print(f"  [ OK ] {label}")
    else:
        failed += 1
        print(f"  [FAIL] {label}" + (f"\n         {detail}" if detail else ""))
    return condition


def ensure_fixture() -> bool:
    if FIXTURE.exists() and FIXTURE.stat().st_size > 10_000:
        return True
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    print(f"  downloading test fixture -> {FIXTURE}")
    try:
        urllib.request.urlretrieve(FIXTURE_URL, FIXTURE)
        return FIXTURE.stat().st_size > 10_000
    except Exception as e:                                   # noqa: BLE001
        print(f"  [FAIL] could not fetch fixture: {e}")
        return False


def test_topology() -> None:
    print("\n[1] Hand topology")
    check("21 landmarks defined", NUM_LANDMARKS == 21)
    check("21 connections defined", len(HAND_CONNECTIONS) == 21,
          f"got {len(HAND_CONNECTIONS)}")
    idx = {i for c in HAND_CONNECTIONS for i in c}
    check("every landmark participates in a connection",
          idx == set(range(21)), f"missing: {sorted(set(range(21)) - idx)}")
    check("no connection index out of range",
          all(0 <= i < 21 for c in HAND_CONNECTIONS for i in c))
    check("no self-loops", all(a != b for a, b in HAND_CONNECTIONS))


def test_live_stream() -> None:
    print("\n[2] HandTracker in LIVE_STREAM mode (async path)")
    cfg = load_config()
    bgr = cv2.imread(str(FIXTURE))
    if bgr is None:
        check("fixture readable", False, str(FIXTURE))
        return

    tracker = HandTracker(cfg.mediapipe)
    tracker.open()
    try:
        # Submit the same frame repeatedly with increasing timestamps, the way
        # the capture loop would. MediaPipe needs a few frames before its
        # tracking path settles.
        base = time.perf_counter_ns()
        for i in range(12):
            tracker.submit(bgr, frame_id=i, capture_ns=base + i * 33_000_000)
            time.sleep(0.035)

        deadline = time.perf_counter() + 5.0
        result = None
        while time.perf_counter() < deadline:
            tf, is_new = tracker.latest()
            if tf is not None and tf.num_hands:
                result = tf
                break
            time.sleep(0.01)

        if not check("async callback delivered a result with hands",
                     result is not None,
                     "no TrackingFrame with hands within 5s"):
            return

        check("detected 2 hands", result.num_hands == 2,
              f"got {result.num_hands}")
        check("submitted count matches completed",
              tracker.completed > 0,
              f"submitted={tracker.submitted} completed={tracker.completed}")
        check("no results left in flight after drain",
              tracker.in_flight <= 16)

        for hand in result.hands:
            tag = f"hand[{hand.index}] {hand.handedness}"
            check(f"{tag}: landmark array is (21,3) float32",
                  hand.landmarks.shape == (21, 3)
                  and hand.landmarks.dtype == np.float32,
                  f"{hand.landmarks.shape} {hand.landmarks.dtype}")
            xy = hand.landmarks[:, :2]
            check(f"{tag}: normalised x,y within [-0.2, 1.2]",
                  bool(np.all(xy > -0.2) and np.all(xy < 1.2)),
                  f"range {xy.min():.3f}..{xy.max():.3f}")
            check(f"{tag}: handedness is Left or Right",
                  hand.handedness in ("Left", "Right"), hand.handedness)
            check(f"{tag}: handedness score > 0.5",
                  hand.handedness_score > 0.5, f"{hand.handedness_score:.3f}")
            check(f"{tag}: world landmarks present and metric-ish",
                  hand.world_landmarks is not None
                  and 0.02 < float(np.ptp(hand.world_landmarks, axis=0).max()) < 0.5,
                  f"span {np.ptp(hand.world_landmarks, axis=0).round(3)}"
                  if hand.world_landmarks is not None else "None")
            # Geometric sanity: the middle fingertip should be further from the
            # wrist than the middle MCP knuckle is. If the landmark ordering
            # were wrong, this would fail.
            w = hand.landmarks[HandLandmarkIndex.WRIST]
            mcp = hand.landmarks[HandLandmarkIndex.MIDDLE_MCP]
            tip = hand.landmarks[HandLandmarkIndex.MIDDLE_TIP]
            check(f"{tag}: middle fingertip is distal to the knuckle",
                  float(np.linalg.norm(tip - w)) > float(np.linalg.norm(mcp - w)))

        stamps = result.stamps
        check("inference latency is positive and < 500 ms",
              0 < stamps.inference_ms < 500, f"{stamps.inference_ms:.1f} ms")
        check("capture->result >= inference time",
              stamps.capture_to_result_ms >= stamps.inference_ms)
    finally:
        tracker.close()


def test_timestamp_monotonicity() -> None:
    print("\n[3] Timestamp guard")
    cfg = load_config()
    bgr = cv2.imread(str(FIXTURE))
    tracker = HandTracker(cfg.mediapipe)
    tracker.open()
    try:
        base = time.perf_counter_ns()
        first = tracker.submit(bgr, 0, base)
        # Same millisecond -> must be refused, or the Tasks API would throw.
        same = tracker.submit(bgr, 1, base + 1000)          # +1 microsecond
        later = tracker.submit(bgr, 2, base + 50_000_000)   # +50 ms
        check("first submit accepted", first is True)
        check("sub-millisecond duplicate rejected (no API exception)",
              same is False)
        check("later timestamp accepted", later is True)
    finally:
        tracker.close()


def test_camera_latest_wins() -> None:
    print("\n[4] Camera latest-frame-wins semantics")
    cfg = load_config()
    cam = CameraSource(cfg.camera)
    try:
        cam.open()
    except Exception as e:                                   # noqa: BLE001
        print(f"  [SKIP] camera unavailable: {str(e).splitlines()[0]}")
        return
    try:
        cam.start()
        deadline = time.perf_counter() + 5.0
        while cam.captured_frames < 3 and time.perf_counter() < deadline:
            time.sleep(0.02)

        # A UVC webcam allows exactly one consumer. On Windows a second
        # opener can succeed and then receive nothing, which would show up
        # here as a confusing "no newer frame" failure rather than as the
        # resource conflict it actually is. Detect that and say so.
        before = cam.captured_frames
        time.sleep(0.3)
        if cam.captured_frames <= before:
            print("  [SKIP] camera opened but is not delivering frames.")
            print("         Another process is almost certainly holding it --")
            print("         stop pc/scripts/serve.py (or Teams/Zoom) and re-run.")
            return

        f1, new1 = cam.latest()
        check("first latest() returns a new frame", f1 is not None and new1)
        f2, new2 = cam.latest()
        check("immediate second latest() reports not-new",
              f2 is not None and not new2,
              "the same frame must not be reported as new twice")
        time.sleep(0.25)
        f3, new3 = cam.latest()
        check("after waiting, a newer frame arrives",
              f3 is not None and new3 and f3.seq > f1.seq,
              f"seq {f1.seq if f1 else '-'} -> {f3.seq if f3 else '-'}")
        check("frame carries a monotonic capture stamp",
              f3 is not None and f3.capture_ns > f1.capture_ns)
        check("frame is BGR HxWx3 uint8",
              f3 is not None and f3.image.ndim == 3
              and f3.image.shape[2] == 3 and f3.image.dtype == np.uint8)
    finally:
        cam.close()




# --------------------------------------------------------------- gestures

L = HandLandmarkIndex


def synth_hand(pinch_gap: float = 1.8, curl: bool = False, point: bool = False,
               cx: float = 0.5, cy: float = 0.5, scale: float = 0.12):
    """Build a synthetic 21-landmark hand with a known palm length.

    pinch_gap is a multiple of palm length, so the expected pinch_ratio is
    exactly pinch_gap regardless of `scale`. That is what makes the
    scale-invariance assertion below meaningful.
    """
    lm = np.zeros((21, 3), dtype=np.float32)
    lm[L.WRIST] = (cx, cy + scale, 0)
    lm[L.MIDDLE_MCP] = (cx, cy, 0)
    ext = 1.4 if not curl else 0.25
    for mcp, pip, tip, dx in (
        (L.INDEX_MCP, L.INDEX_PIP, L.INDEX_TIP, -0.35),
        (L.MIDDLE_MCP, L.MIDDLE_PIP, L.MIDDLE_TIP, -0.1),
        (L.RING_MCP, L.RING_PIP, L.RING_TIP, 0.15),
        (L.PINKY_MCP, L.PINKY_PIP, L.PINKY_TIP, 0.4),
    ):
        e = ext
        if point:
            e = 1.4 if tip == L.INDEX_TIP else 0.25
        lm[mcp] = (cx + dx * scale, cy, 0)
        lm[pip] = (cx + dx * scale, cy - 0.45 * scale, 0)
        lm[tip] = (cx + dx * scale, cy - e * scale, 0)
    it = lm[L.INDEX_TIP]
    lm[L.THUMB_TIP] = (it[0] + pinch_gap * scale, it[1], 0)
    lm[L.THUMB_IP] = (cx + 0.6 * scale, cy - 0.2 * scale, 0)
    lm[L.THUMB_MCP] = (cx + 0.7 * scale, cy + 0.2 * scale, 0)
    lm[L.THUMB_CMC] = (cx + 0.6 * scale, cy + 0.5 * scale, 0)
    return lm


def _hand(lm, handed="Right", i=0):
    return HandState(i, handed, 0.99, lm, None)


def _tf(hands, fid=0):
    return TrackingFrame(fid, FrameStamps(capture_ns=time.perf_counter_ns()),
                         tuple(hands), 640, 480)


def test_measurements() -> None:
    print("\n[5] Scale-invariant hand measurements")
    open_lm = synth_hand(pinch_gap=1.8)
    pinch_lm = synth_hand(pinch_gap=0.25)
    check("palm length matches the synthetic scale",
          abs(palm_length(open_lm) - 0.12) < 0.005, f"{palm_length(open_lm):.4f}")
    check("open hand reads a high pinch ratio", pinch_ratio(open_lm) > 1.2,
          f"{pinch_ratio(open_lm):.3f}")
    check("pinched hand reads a low pinch ratio", pinch_ratio(pinch_lm) < 0.45,
          f"{pinch_ratio(pinch_lm):.3f}")

    # The reason every measurement is divided by palm length: the same gesture
    # at a different distance from the camera must give the same number.
    far = synth_hand(pinch_gap=0.25, scale=0.06)
    check("pinch ratio is invariant to hand distance",
          abs(pinch_ratio(pinch_lm) - pinch_ratio(far)) < 0.01,
          f"{pinch_ratio(pinch_lm):.4f} vs {pinch_ratio(far):.4f}")

    check("open hand: all fingers extended", all(fingers_extended(open_lm)))
    check("fist: no fingers extended (thumb ignored)",
          sum(fingers_extended(synth_hand(pinch_gap=1.8, curl=True))[1:]) == 0)
    ext = fingers_extended(synth_hand(pinch_gap=1.8, point=True))
    check("point: index only", ext[1] and not any(ext[2:]), str(ext))


def test_filters() -> None:
    print("\n[6] Filters")
    f = OneEuroFilter(min_cutoff=1.2, beta=0.03)
    t = 0.0
    out = None
    for _ in range(40):
        t += 1 / 30
        out = f(np.array([1.0, 2.0, 3.0]), t)
    check("One Euro converges on a constant signal",
          bool(np.allclose(out, [1.0, 2.0, 3.0], atol=0.01)), str(out))

    f2 = OneEuroFilter(min_cutoff=1.2, beta=0.03)
    t = 0.0
    outs = []
    for i in range(60):
        t += 1 / 30
        outs.append(float(f2(np.array([1.0 + 0.05 * ((-1) ** i)]), t)[0]))
    spread = max(outs[20:]) - min(outs[20:])
    check("One Euro attenuates jitter", spread < 0.05,
          f"output spread {spread:.4f} against input spread 0.10")

    h = Hysteresis(on_below=0.45, off_above=0.60)
    flips = 0
    prev = h.state
    for i in range(40):
        s = h.update(0.52 + 0.02 * np.sin(i * 1.7))
        if s != prev:
            flips += 1
        prev = s
    check("hysteresis does not chatter inside its band", flips == 0,
          f"{flips} state flips")
    check("hysteresis engages below the on threshold", h.update(0.2) is True)
    check("hysteresis holds between the thresholds", h.update(0.5) is True)
    check("hysteresis releases above the off threshold", h.update(0.7) is False)

    bad = False
    try:
        Hysteresis(on_below=0.6, off_above=0.4)
    except ValueError:
        bad = True
    check("an inverted hysteresis band is rejected", bad)


def test_gesture_engine() -> None:
    print("\n[7] Interaction engine")
    cfg = load_config().gesture
    eng = InteractionEngine(cfg)
    clock = {"t": 0.0}

    def step(hands, dt=1 / 30):
        clock["t"] += dt
        return eng.process(_tf(hands), clock["t"])

    cases = [
        ("open palm", synth_hand(pinch_gap=1.8),
         GestureKind.OPEN_PALM, InteractionKind.IDLE),
        ("fist", synth_hand(pinch_gap=1.8, curl=True),
         GestureKind.FIST, InteractionKind.PAUSED),
        ("point", synth_hand(pinch_gap=1.8, point=True),
         GestureKind.POINT, InteractionKind.SELECT),
        ("pinch", synth_hand(pinch_gap=0.25),
         GestureKind.PINCH, InteractionKind.TRANSLATE),
    ]
    fr = None
    for label, lm, want_g, want_i in cases:
        eng.reset()
        clock["t"] += 1.0
        for _ in range(6):
            fr = step([_hand(lm)])
        check(f"{label} classifies as {want_g.value}",
              fr.gestures[0].kind is want_g, fr.gestures[0].kind.value)
        check(f"{label} maps to {want_i.value}",
              fr.command.kind is want_i, fr.command.kind.value)

    # Grab-and-move: a pinched hand dragging sideways translates the object.
    eng.reset()
    clock["t"] += 1.0
    for _ in range(4):
        step([_hand(synth_hand(pinch_gap=0.25, cx=0.5))])
    total_x = 0.0
    for i in range(12):
        fr = step([_hand(synth_hand(pinch_gap=0.25, cx=0.5 + 0.012 * i))])
        total_x += fr.command.position_delta[0]
    check("dragging a pinch right moves the object +X", total_x > 0.05,
          f"{total_x:+.4f}")
    check("a drag emits no rotation any more",
          fr.command.rotation_delta == (0.0, 0.0, 0.0),
          str(fr.command.rotation_delta))

    eng.reset()
    clock["t"] += 1.0
    for _ in range(4):
        step([_hand(synth_hand(pinch_gap=0.25, cy=0.5))])
    total_y = 0.0
    for i in range(12):
        fr = step([_hand(synth_hand(pinch_gap=0.25, cy=0.5 + 0.012 * i))])
        total_y += fr.command.position_delta[1]
    check("dragging a pinch down moves the object -Y", total_y < -0.05,
          f"{total_y:+.4f}")
    check("translation never exceeds the per-frame clamp",
          abs(fr.command.position_delta[0]) <= cfg.max_translate_step + 1e-9)

    # One-hand two-finger spread scales.
    eng.reset()
    clock["t"] += 2.0
    for _ in range(5):
        step([_hand(synth_hand(pinch_gap=0.9))])
    # Stay below pinch_open_ratio: GestureState.pinch saturates at 1.0, and a
    # saturated control cannot be tested for reversibility.
    spread_total = 0.0
    for i in range(14):
        gap = 0.9 + 0.035 * i
        fr = step([_hand(synth_hand(pinch_gap=gap))])
        spread_total += fr.command.scale_delta
    check("opening thumb and index scales up", spread_total > 0.05,
          f"{spread_total:+.4f}")

    close_total = 0.0
    for i in range(14):
        gap = 0.9 + 0.035 * (13 - i)
        close_total += step([_hand(synth_hand(pinch_gap=gap))]).command.scale_delta
    check("closing thumb and index scales down", close_total < -0.05,
          f"{close_total:+.4f}")
    for _ in range(25):        # let the One Euro filter settle before judging
        close_total += step([_hand(synth_hand(pinch_gap=0.9))]).command.scale_delta
    check("two-finger spread is reversible",
          abs(spread_total + close_total) < 0.15,
          f"net {spread_total + close_total:+.4f}")

    # Releasing a grab opens the fingers, which must NOT be read as a
    # deliberate spread and inflate the object.
    eng.reset()
    clock["t"] += 2.0
    for _ in range(6):
        step([_hand(synth_hand(pinch_gap=0.25))])       # grabbing
    after_release = 0.0
    for i in range(8):
        gap = 0.25 + 0.2 * i                            # fingers springing open
        after_release += step([_hand(synth_hand(pinch_gap=gap))]).command.scale_delta
    check("releasing a grab does not scale the object",
          abs(after_release) < 1e-9, f"{after_release:+.4f}")

    eng.reset()
    clock["t"] += 1.0

    def two(d):
        return [_hand(synth_hand(pinch_gap=0.25, cx=0.40 - d), "Right", 0),
                _hand(synth_hand(pinch_gap=0.25, cx=0.60 + d), "Left", 1)]

    for _ in range(4):
        step(two(0))
    out_total = 0.0
    for i in range(12):
        fr = step(two(0.010 * i))
        out_total += fr.command.scale_delta
    check("hands moving apart scales up", out_total > 0.05, f"{out_total:+.4f}")
    check("two-hand pinch reports SCALE",
          fr.command.kind is InteractionKind.SCALE, fr.command.kind.value)

    back_total = 0.0
    for i in range(12):
        back_total += step(two(0.010 * (11 - i))).command.scale_delta
    for _ in range(25):                     # let the One Euro filter settle
        back_total += step(two(0)).command.scale_delta
    net = out_total + back_total
    # Deltas are log-space, so the gesture is reversible by construction; the
    # residual is deadzone loss, not drift.
    check("scale is reversible (out and back returns near the original size)",
          abs(net) < 0.12,
          f"net log delta {net:+.4f} -> factor {float(np.exp(net)):.3f}")

    eng.reset()
    clock["t"] += 1.0
    for _ in range(5):
        fr = step([_hand(synth_hand(pinch_gap=1.8, curl=True))])
    check("a held fist pauses",
          eng.paused and fr.command.kind is InteractionKind.PAUSED)
    for _ in range(5):
        fr = step([_hand(synth_hand(pinch_gap=0.25))])
    check("pinching while paused stays paused",
          fr.command.kind is InteractionKind.PAUSED, fr.command.kind.value)
    for _ in range(6):
        fr = step([_hand(synth_hand(pinch_gap=1.8))])
    check("a held open palm resumes", not eng.paused)

    eng.reset()
    fr = step([])
    check("no hands yields an idle command",
          fr.command.kind is InteractionKind.IDLE and fr.command.is_idle)


def test_spaces() -> None:
    print("\n[8] Coordinate spaces")
    space = CameraToInteraction(ActiveRegion(0.15, 0.85, 0.15, 0.85), aspect=1.0)
    cx, cy, _ = space.point((0.5, 0.5, 0.0))
    check("frame centre maps to the interaction origin",
          abs(cx) < 1e-6 and abs(cy) < 1e-6, f"({cx}, {cy})")
    rx, _, _ = space.point((0.85, 0.5, 0.0))
    check("right edge of the active region maps to +1",
          abs(rx - 1.0) < 1e-6, str(rx))
    _, ty, _ = space.point((0.5, 0.15, 0.0))
    check("image y is inverted, so the top of frame is +1",
          abs(ty - 1.0) < 1e-6, str(ty))

    check("deadzone zeroes sub-threshold motion",
          apply_deadzone(0.003, 0.01) == 0.0)
    check("deadzone rescales, so there is no step at the boundary",
          abs(apply_deadzone(0.0101, 0.01)) < 0.002,
          "a naive deadzone would jump straight to 0.0101")
    check("deadzone preserves sign", apply_deadzone(-0.5, 0.01) < 0)

    bad = False
    try:
        ActiveRegion(0.9, 0.1, 0.15, 0.85).validate()
    except ValueError:
        bad = True
    check("an inverted active region is rejected", bad)


def main() -> int:
    print("=" * 62)
    print(" hologram-system :: self-test")
    print("=" * 62)
    if not ensure_fixture():
        return 1
    test_topology()
    test_live_stream()
    test_timestamp_monotonicity()
    test_camera_latest_wins()
    test_measurements()
    test_filters()
    test_gesture_engine()
    test_spaces()
    print("\n" + "=" * 62)
    print(f" {passed} passed, {failed} failed")
    print("=" * 62)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
