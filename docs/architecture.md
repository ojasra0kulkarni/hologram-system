# Architecture decisions

Decisions recorded as they are made, with the evidence behind them. Phase 1
only; later phases append to this file.

---

## Layering

```
camera thread          CameraSource      latest-frame slot, no queue
      |
      v
capture/render loop    submit()          BGR -> RGB -> mp.Image
      |
      v
MediaPipe worker       detect_async      LIVE_STREAM, own thread
      |
      v
result callback        HandState         numpy, no mediapipe types escape
      |
      v
(Phase 2) gesture engine -> (Phase 5) websocket -> (Phase 6) iPhone renderer
```

The hard rule: **nothing downstream of `hologram_pc.vision.types` imports
mediapipe or cv2.** The gesture engine, the protocol and the renderer consume
`HandState` / `TrackingFrame` only. That keeps the landmark backend swappable
and satisfies the spec's requirement that objects know nothing about MediaPipe,
the webcam, or the network.

---

## Deviations from the project structure in the brief

The brief sketches `pc/vision/`, `pc/interaction/`, `pc/networking/`, etc. as
top-level directories. Implemented as `pc/hologram_pc/{vision,interaction,...}`
instead, because:

* Python needs a single importable package root. Bare sibling directories under
  `pc/` would either require `sys.path` gymnastics per module or collide with
  common names (`server`, `config`) already on the path.
* `pc/config/` (JSON) and `pc/scripts/` (entry points) stay outside the package,
  since they are data and executables rather than importable code.

The module *names* and responsibilities are exactly as specified. Only the
nesting changed.

---

## Camera capture: a single slot, not a queue

`CameraSource` runs a dedicated grab thread that overwrites one `Frame` slot.
There is no `queue.Queue` anywhere in the capture path.

The brief says "prefer dropping stale frames over building a queue of old
frames". A queue with `maxsize=1` would satisfy that by convention; a single
overwritten slot satisfies it *structurally* — a backlog is unrepresentable.
`latest()` additionally returns an `is_new` flag so the consumer can tell a
fresh frame from a re-read of the same one without comparing timestamps.

The same pattern is used for landmark results in `HandTracker`.

---

## MediaPipe LIVE_STREAM, and the timestamp trap

`RunningMode.LIVE_STREAM` with `detect_async` is the asynchronous mode:
inference runs on a MediaPipe-owned thread and calls `result_callback` when
done, so our loop never blocks on the model.

The Tasks API requires timestamps handed to `detect_async` to be **strictly
increasing integer milliseconds**. At 30 fps two frames can land inside the
same millisecond, and submitting both throws. `HandTracker.submit()` derives
`ts_ms` from a monotonic `perf_counter_ns` origin and silently returns `False`
rather than submitting a non-increasing stamp. This is covered by a self-test
assertion (`sub-millisecond duplicate rejected`).

Correlating a result back to its frame is done with a bounded `OrderedDict`
keyed by `ts_ms`, capped at 16 entries. A result whose entry has been evicted
is dropped rather than paired with the wrong frame.

---

## MediaPipe 1.x removed the legacy `solutions` API

Verified on the installed package:

```
>>> import mediapipe.python.solutions
ModuleNotFoundError: No module named 'mediapipe.framework'
```

Most tutorials online still use `mp.solutions.hands` and
`mp.solutions.drawing_utils.draw_landmarks(...)`. Those do not exist in
mediapipe 1.0.1. Consequences:

* The 21-point connection topology is declared explicitly in
  `vision/types.py::HAND_CONNECTIONS` instead of being imported.
* The skeleton overlay is drawn with plain OpenCV calls in `vision/overlay.py`.

This is a net positive — the drawing code is debug-only and now has no
dependency on a deprecated API — but it is the single most likely thing to
confuse someone cross-referencing an older tutorial.

---

## GPU acceleration is not available on Windows

Tested directly rather than assumed (`pc/scripts/check_env.py` does this on
every run):

| Delegate | Result on the reference machine |
|----------|--------------------------------|
| `CPU`    | constructs, works              |
| `GPU`    | `ValidatedGraphConfig Initialization failed.` |

MediaPipe ships its GPU delegate for Linux and Android; the Windows Python
wheel is CPU/XNNPACK only. **The RTX 3050 cannot be used for hand tracking**,
and no amount of configuration changes that.

This turns out not to matter: CPU inference measures **13 ms** per frame, which
sustains 30 fps with roughly 2× headroom. The camera, not the model, is the
bottleneck. See [latency.md](latency.md).

The config still accepts `"delegate": "gpu"`, and `HandTracker` will try GPU
first and fall back to CPU with a warning — so the day a Windows GPU delegate
ships, it is a one-line config change. `"auto"` deliberately resolves to CPU
rather than paying the construction-failure cost on every startup.

---

## Manual exposure is a latency decision, not an image-quality one

The largest single latency win found in Phase 1 had nothing to do with the
model. Measured on the reference machine at 640×480:

| Exposure | Capture rate | Mean brightness |
|----------|-------------|-----------------|
| auto     | 7.5 fps     | 17.2 |
| −4       | 16.0 fps    | 16.8 |
| **−5**   | **30.0 fps**| **16.6** |
| −6       | 30.0 fps    | 16.7 |
| −7       | 30.0 fps    | 3.1 (unusably dark) |

In a dim room, auto-exposure lengthens the sensor integration time and the UVC
driver quarters the frame rate to pay for it. At 7.5 fps the newest hand
position can be up to **133 ms stale** — an order of magnitude worse than the
13 ms of inference, and it would have silently dominated the entire latency
budget of the finished system.

Note the brightness column: auto-exposure was delivering *no extra brightness*
for that 4× frame-rate cost. Locking to −5 is strictly better here.

Default is therefore `auto_exposure: false, exposure: -5.0`, configurable per
machine. On a well-lit setup, `-4` or auto may be preferable; that is a local
config change, not a code change.

---

## Pixel format

The reference webcam ignores the `MJPG` request and delivers `YUY2`
regardless — it exposes only one pixel format. At 640×480×30 fps YUY2 is
~18 MB/s, comfortably inside USB 2.0, so this costs nothing here. The request
is kept (it does help higher-resolution cameras) and the camera now logs when
the format it delivers differs from the one asked for, so nobody chases a
phantom MJPG speedup.

---

## Coordinate spaces

`HandState` carries two representations, deliberately:

* `landmarks` — normalised image space, x/y in [0,1], z relative to the wrist.
  Correct for anything drawn *on the camera image*.
* `world_landmarks` — metric, origin at the hand's geometric centre, camera-pose
  independent. Correct for anything that needs a **scale-invariant** measurement
  — which the Phase 2 pinch threshold does, since a pinch is the same physical
  gesture whether the hand is near or far from the lens.

The `Camera → Interaction → Object → Render` chain from the brief is not yet
built; Phase 1 stops at producing both representations cleanly. Building the
transform stack before there is a consumer for it would be guesswork.

---

## Benign MediaPipe warnings

These appear on stderr on every run and are **not** faults:

```
W0000 ... landmark_projection_calculator.cc:81] Using NORM_RECT without
IMAGE_DIMENSIONS is only supported for the square ROI. Provide IMAGE_DIMENSIONS
or use PROJECTION_MATRIX.
```

Emitted from inside the shipped `hand_landmarker.task` graph, on a non-square
input. There is no public API to pass `IMAGE_DIMENSIONS` into a prebuilt Tasks
bundle, and landmark accuracy is unaffected -- verified against the reference
image, where all 21 landmarks land correctly on both hands.

```
INFO: Created TensorFlow Lite XNNPACK delegate for CPU.
WARNING: Logging before InitGoogle() is written to STDERR
```

Normal startup chatter from the CPU inference backend.
