# Test plan

Three suites, all runnable:

```powershell
python pc\scripts\check_env.py                    # environment
python pc\scripts\selftest.py                     # 70 assertions, no webcam needed
python pc\scripts\serve.py --port 8137            # (leave running)
python pc\scripts\test_protocol.py --port 8137    # 26 assertions, network
node client\test\render-test.mjs --port 8137      # 23 assertions, real browser
```

> Run `selftest.py` with the **server stopped**. A UVC webcam allows one
> consumer, so the camera section skips (with an explanation) while
> `serve.py` holds the device.

Totals: **119 automated assertions, 0 failing.**

---

## Suite 1 — `selftest.py` (70 assertions)

No webcam pointing at a hand required; drives the real async tracker over a
bundled reference image.

| Section | Covers | Result |
|---------|--------|--------|
| 1 Hand topology | 21 landmarks, 21 connections, no orphans or self-loops | pass |
| 2 LIVE_STREAM async path | callback fires, 2 hands, `(21,3) float32`, handedness, world landmarks, landmark ordering, latency sanity | pass |
| 3 Timestamp guard | sub-millisecond duplicate rejected; increasing stamp accepted | pass |
| 4 Camera latest-wins | new-once semantics, newer frame supersedes, monotonic stamp, BGR uint8 | pass |
| 5 Scale-invariant measurement | palm length, pinch ratio, **invariance to hand distance**, finger extension for open/fist/point | pass |
| 6 Filters | One Euro convergence + jitter attenuation; hysteresis no-chatter, engage, hold, release, invalid band rejected | pass |
| 7 Interaction engine | all five gestures classify and map to the right command; pinch-drag rotates X and Y; per-frame clamp; two-hand scale; **scale reversibility**; pause latch/resume; no-hands idle | pass |
| 8 Coordinate spaces | centre→origin, edge→±1, y inversion, deadzone rescaling and sign, invalid region rejected | pass |

## Suite 2 — `test_protocol.py` (26 assertions)

Runs against a live server.

| Section | Covers | Result |
|---------|--------|--------|
| 1 HTTP | `/api/status`, pipeline running, 30 fps, object catalog, bundle served | pass |
| 2 Handshake | hello first, version, `staleMs`/`sendHz`, object list | pass |
| 3 Control stream | messages arrive, **avg 70 bytes**, strictly increasing timestamps, required fields, zero fields omitted | pass |
| 4 Ping/pong | pong echoes client stamp, loopback RTT 0.35 ms | pass |
| 5 Debug stream | **not sent until subscribed** (the iPhone never gets landmarks), arrives after subscribe, 63 floats per hand | pass |
| 6 Object switching | broadcast to all clients | pass |
| 7 Robustness | malformed JSON, unknown type, unknown object — connection survives | pass |
| 8 Multi-client | two clients both get hello and the control stream | pass |

## Suite 3 — `render-test.mjs` (23 assertions)

Real Chromium, real WebGL, real WebSocket to the PC. Writes screenshots to
`docs/`.

| Section | Covers | Result |
|---------|--------|--------|
| 1 WebGL | WebGL2 context available | pass |
| 2 Dev UI | four panels, object and hologram canvases render visible geometry, **all four quadrants have content**, MJPEG feed decodes at 640×480, WebSocket open, server stats arrive | pass |
| 3 Test pattern | renders through the four-camera pipeline, appears in all four views | pass |
| 4 Object registry | both objects listed, HolographicCore renders after switching | pass |
| 5 Calibration | panel opens, change persists to localStorage | pass |
| 6 iPhone mode | no dev chrome, four views on a 402×874 viewport, live connection, no uncaught errors | pass |
| 7 Console hygiene | no uncaught errors in the dev UI | pass |

Note: headless WebGL runs on SwiftShader (software). It proves the scene
graph, compositor and calibration maths are correct. It says **nothing** about
frame rate — that must be measured on the real iPhone.

---

## Manual checks — need a human, a hand, and the physical pyramid

These cannot be automated. Everything above is green; these are the sign-off
gate for the physical build.

### Hand tracking

| # | Check | How | Status |
|---|-------|-----|--------|
| M1 | Camera image exposed correctly | HUD `brightness` > 12 | pass (85.6) |
| M2 | One hand tracks | skeleton follows hand | pass |
| M3 | Two hands track at once | `hands: 2` | pass |
| M4 | Handedness correct | label matches physical hand | pass |
| M5 | Mirroring feels right | moving right moves skeleton right | **pending** |
| M6 | Tracking survives fast motion | reacquires within ~1 s | **pending** |

### Gestures

| # | Check | Expected | Status |
|---|-------|----------|--------|
| M7 | Pinch engages | Panel 3 shows `PINCH / ROTATE` | **pending** |
| M8 | Pinch + horizontal drag | atom spins about Y | **pending** |
| M9 | Pinch + vertical drag | atom tips about X | **pending** |
| M10 | Two-hand pinch apart | atom scales up | **pending** |
| M11 | Two-hand pinch together | atom scales down; returning to the start restores the original size | **pending** |
| M12 | Fist | `PAUSED`, object freezes | **pending** |
| M13 | Open palm | resumes | **pending** |
| M14 | Point | `SELECT` | **pending** |

### iPhone and pyramid

| # | Check | Status |
|---|-------|--------|
| M15 | iPhone loads the page over LAN | **pending** |
| M16 | WebSocket connects; HUD shows "connected" | **pending** |
| M17 | Add to Home Screen gives a chrome-free display | **pending** |
| M18 | Four views visible on the phone | **pending** |
| M19 | Test pattern labels readable on all four acrylic faces | **pending** |
| M20 | Per-view mirror settings found that read correctly | **pending** |
| M21 | Object rotates consistently across all four faces | **pending** |
| M22 | Calibration survives reload | **pending** |
| M23 | Sustained 60 fps on the iPhone | **pending** |
| M24 | Performance mode measurably raises frame rate | **pending** |
| M25 | Killing and restarting the PC server auto-reconnects | **pending** |
| M26 | Screen stays awake for 10 minutes | **pending** |

M23 in particular cannot be inferred from anything measured so far: the
headless browser renders in software, and the desktop preview runs on an
RTX 3050. Only the phone can answer it.
