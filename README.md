# hologram-system

Interactive pseudo-holographic display. A PC webcam tracks your hands, a
gesture engine turns that into object-control commands, and an iPhone under a
4-sided acrylic pyramid renders the object locally in four views.

Only compact state crosses the network — **70 bytes per frame**. No camera
frames, no rendered video, no cloud, no internet after load.

```
  webcam ─▶ MediaPipe ─▶ gesture engine ─▶ WebSocket ─▶ iPhone ─▶ pyramid
           (13 ms)       (deltas only)     (70 B)      (4 views)
```

---

## Status

| Phase | Scope | State |
|-------|-------|-------|
| 1 | Camera + MediaPipe hand tracking | done |
| 2 | Gesture engine | done |
| 3 | Atom renderer | done |
| 4 | PC four-panel UI | done |
| 5 | WebSocket protocol + server | done |
| 6 | iPhone renderer | done |
| 7 | Four-view hologram output | done |
| 8 | Calibration | done |
| 9 | Object plugin pipeline | done |
| 10 | HolographicCore placeholder | done |
| 19 | Jarvis audio hook | interface defined, PC-side tap not built |

**119 automated assertions, 0 failing.** See [docs/test-plan.md](docs/test-plan.md)
for what is verified and what still needs a human with the physical pyramid.

Three objects ship: a glowing blue **Atom**, an original **Holographic Core**,
and an **Arc Reactor** loaded from a downloaded glTF model.

Measured on the reference machine: 30 fps capture, 13 ms inference,
14.9 ms camera→hand-state, 0.35 ms loopback RTT, 70-byte control messages.

---

## Assets

Two binaries are not in this repository, because between them they are 27 MB
that every clone would carry forever. Both drop into `models/`.

| File | Where it comes from |
| --- | --- |
| `hand_landmarker.task` | Google's MediaPipe hand-landmark model. Free download: <https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task> |
| `arc_reactor.glb` | The 3D object the pyramid renders. Any `.glb` works &mdash; see [Adding a new object](#adding-a-new-object) to point the client at a different one. |

Without `hand_landmarker.task` the tracker will not start. Without a `.glb` the
client loads but has nothing to render.

## Quick start (Windows)

```powershell
cd O:\A_Projects\hologram-system

# 1. Python side  (MediaPipe has no 3.13 wheels -- 3.11 is required)
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r pc\requirements.txt
python pc\scripts\download_model.py
python pc\scripts\check_env.py

# 2. Client bundle
cd client
npm install
npm run build
cd ..

# 3. Run
python pc\scripts\serve.py
```

Then open `http://localhost:8080/` on the PC, and the printed LAN address on
the iPhone.

Full instructions: [docs/setup-windows.md](docs/setup-windows.md) ·
[docs/setup-iphone.md](docs/setup-iphone.md)

---

## The four panels

![Development UI](ui-dev.png)

1. **Live camera** — webcam, hand skeleton, handedness, FPS, latency
2. **Clean object** — the object alone, no camera, no hands
3. **Interaction** — camera + landmarks + gesture/action/confidence readout
4. **Hologram output** — exactly what the iPhone shows, four views

---

## Gestures

| Gesture | Action |
|---------|--------|
| **Pinch + drag** | **grab and move** the object through space |
| **Thumb-index spread** (one hand, open) | **scale** bigger / smaller |
| Two-hand pinch, apart / together | scale (more precise) |
| Fist (held) | pause |
| Open palm (held) | resume |
| Point | select |

Objects **spin on their own** — there is no manual rotation binding. A
rotationally symmetric object barely appears to move when it spins, so in a
pyramid rotation is a poor way to show life. Translation is unmistakable, so
the grab gesture is spent on it.

All thresholds are ratios of **palm length**, not pixels, so a pinch is the
same gesture whether your hand is 30 cm or 80 cm from the camera. Tune them in
`pc/config/local.json` — see [docs/calibration.md](docs/calibration.md#gesture-tuning).

---

## Layout

```
pc/
  hologram_pc/
    config.py            layered JSON config (default <- local <- CLI)
    pipeline.py          the real-time loop, on its own thread
    vision/              camera, MediaPipe LIVE_STREAM wrapper, types, overlay
    interaction/         filters, gestures, coordinate spaces, engine
    networking/          wire protocol
    server/              aiohttp: static + WebSocket + dev-only MJPEG
  config/default.json    every tunable value
  scripts/               check_env, download_model, selftest, serve,
                         phase1_preview, test_protocol

client/
  src/
    core/Stage.ts        renderer, rAF loop, object host
    hologram/            FourViewCompositor, calibration, test pattern
    objects/             HologramObject contract, registry, atom, core
    net/                 protocol types, reconnecting client
    state/realtime.ts    hot state (60 Hz) vs UI state (6 Hz)
    ui/                  devMode (4 panels), hologramMode (iPhone)
  test/render-test.mjs   headless browser verification

docs/
  setup-windows.md  setup-iphone.md  calibration.md
  architecture.md   latency.md       test-plan.md  adding-objects.md
```

---

## Design rules

1. **Latest state wins.** Capture, inference and broadcast each use a single
   overwritten slot, never a queue. A backlog of stale frames is
   unrepresentable, not merely discouraged.
2. **Monotonic clocks only.** All timing is `perf_counter_ns()`.
3. **Deltas, never absolute pose.** A lost packet costs a fraction of a
   degree instead of a visible snap. The renderer owns object state.
4. **No MediaPipe past the vision layer.** Downstream code consumes
   `HandState` / `TrackingFrame`.
5. **Objects know nothing** about MediaPipe, the webcam, the WebSocket, the
   iPhone, or the UI.
6. **The UI framework is never in the control loop.** Phase 1 measured what
   happens when it is: `cv2.waitKey` alone added ~7 ms.
7. **No magic numbers in source.** Everything tunable is in
   `pc/config/default.json` or the calibration JSON.
8. **Measure, do not guess.** Every number in [docs/latency.md](docs/latency.md)
   is recorded output.

---

## Adding a new object

Two files: the object, and one line in the registry. The renderer, compositor,
calibration, networking and UI are untouched. Worked example:
[docs/adding-objects.md](docs/adding-objects.md).

---

## Known constraints

* **MediaPipe's GPU delegate does not work on Windows** — it ships for
  Linux/Android only. Verified, not assumed. The RTX 3050 is not used for hand
  tracking; CPU inference at 13 ms leaves ~20 ms of headroom per frame.
* **iPhone Safari's Fullscreen API is unreliable** on iPhone, so the client
  does not depend on it. Use Share → Add to Home Screen for a chrome-free
  display.
* **Guest/public Wi-Fi will not work** — AP isolation blocks device-to-device
  traffic. Use a phone hotspot.
* **Capture rate is the latency floor.** At 30 fps the newest hand position
  can be up to ~48 ms old, which is larger than every other term combined.
