# Latency budget

Measured, not estimated. All timing uses `time.perf_counter_ns()` — a
monotonic clock — so nothing here is affected by wall-clock adjustments.

Reference machine: Windows 11, ASUS laptop, RTX 3050 4 GB, 32 GB RAM,
built-in `USB2.0 HD UVC WebCam` at 640×480 YUY2, Python 3.11.4,
mediapipe 1.0.1 (CPU/XNNPACK).

---

## Phase 1 measurements

360 frames over 13 s, `phase1_preview.py --headless -d 12`:

| Stage | avg | p95 | max |
|-------|-----|-----|-----|
| CV inference (`detect_async` → callback) | **13.0 ms** | 14.9 ms | 16.4 ms |
| Capture → hand state available | **14.9 ms** | 16.9 ms | 18.5 ms |
| Host loop cost (our own per-iteration work) | 0.38 ms | — | — |

Rates: capture **30.0 fps**, inference **30.0 fps**, frames dropped **0**.

Inference keeps up with capture exactly, with no backlog — `in-flight` stays
at 1 and the drop counter never moves.

---

## With real hands in frame (operator run, 57 s)

The numbers above are an empty scene. With two hands actually tracking,
1680 frames over 57 s at brightness 85.6:

| Stage | avg | p95 | max |
|-------|-----|-----|-----|
| CV inference | 12.5 ms | 20.1 ms | 23.1 ms |
| Capture → hand state | 21.3 ms | 28.5 ms | 37.7 ms |

Capture held 29.8 fps, inference 29.6 fps, 18 frames dropped out of 1680
(1.1 %, the latest-wins policy behaving exactly as designed), and hands were
detected in **86 %** of frames with a maximum of 2 tracked simultaneously.

Inference barely moved (11.9 → 12.5 ms) — the model does not care much whether
a hand is present. But capture→hands rose from 13.7 to 21.3 ms, and the cause
was not the CV stack at all.

### The HighGUI polling trap

That run reported `host loop cost 15.69 ms` against 0.38 ms headless. Two bugs
in the *debug viewer*, both since fixed:

1. The canvas was rebuilt and re-blitted on every loop iteration, including the
   ~9 in 10 iterations where no new frame or result had arrived.
2. `cv2.waitKey(1)` was called every iteration. On the Windows HighGUI backend
   it blocks for roughly 15 ms regardless of the `1` argument, which throttled
   the entire loop to ~64 Hz. Polling for a finished inference at 64 Hz adds,
   on average, half a polling interval — about 7.5 ms — to measured
   capture→hands. That accounts for almost exactly the 13.7 → 21.3 ms gap.

Both `imshow` and `waitKey` are now gated on `is_new or tracking_is_new`, so
they run at frame rate instead of loop rate. Loop cost fell to **1.55 ms**.

The lesson generalises past this script: **the UI toolkit must never be in the
control loop.** It is the reason the spec insists the PC development UI runs in
a browser rather than driving the real-time loop, and it is why Phase 4 will
serve panels over HTTP from a headless capture process rather than growing this
OpenCV window into a four-panel view.

---

## Where the time actually goes

```
  camera sensor + USB + driver     ~33 ms  (one frame period at 30 fps)
  BGR -> RGB + mp.Image wrap        ~1.9 ms
  MediaPipe inference               13.0 ms
  ------------------------------------------
  camera grab -> hand state         14.9 ms   <- measured
  worst-case age of "latest" hand   ~48 ms    <- + one frame period
```

The dominant term is the **frame period**, not the model. This is why the
exposure fix mattered so much more than anything model-side:

| Exposure mode | Frame period | Worst-case staleness |
|---------------|--------------|----------------------|
| auto (7.5 fps) | 133 ms | ~148 ms |
| manual −5 (30 fps) | 33 ms | ~48 ms |

A 4× reduction in the largest term of the budget, from one config value.
See [architecture.md](architecture.md#manual-exposure-is-a-latency-decision-not-an-image-quality-one).

---

## Headroom

At 13 ms of inference against a 33 ms frame period there is ~20 ms of slack per
frame. That is the budget Phases 2 and 5 draw from:

| Phase | Stage | Budget |
|-------|-------|--------|
| 2 | gesture engine + smoothing | < 1 ms (pure numpy on 21×3 arrays) |
| 5 | JSON encode + WebSocket send | < 2 ms |
| 5 | LAN round trip (Wi-Fi) | 3–15 ms, the main unknown |
| 6 | iPhone render at 60 fps | 16.7 ms frame period |

Projected end-to-end, camera photon → pixel on the iPhone: **~65–85 ms**.
That will be measured, not assumed, once Phase 5 exists — the telemetry
scaffolding in `diagnostics/metrics.py` already has the stage names reserved.

---

## Things deliberately not optimised yet

* **`bgr[:, :, ::-1]` for BGR→RGB.** ~1.9 ms. `cv2.cvtColor` is comparable.
  Not worth touching until it shows up in a profile.
* **Frame copy for the overlay.** `phase1_preview.py` copies the frame before
  drawing so the HUD does not corrupt the source. Performance mode (`p`) skips
  both copy and drawing. Irrelevant to the real control loop, which will not
  draw at all.
* **Resolution.** 640×480 is the right trade-off: MediaPipe downsamples to its
  own input size anyway, so a larger capture buys nothing but bus time and
  exposure pressure.

## Raising the frame rate further

The camera is the bottleneck, so the only way past 30 fps is a camera that does
better than 30 fps. If that becomes worthwhile, a 60 fps UVC webcam at 640×480
would halve the dominant term and bring worst-case staleness to ~28 ms. The
capture layer needs no changes to support it — set `"fps": 60` in
`pc/config/local.json` and the negotiated rate is reported at startup.
