# Pyramid calibration

Aligning the four rendered views to the four physical faces of the acrylic
pyramid. No code changes are needed — everything here is runtime controls,
saved to the browser.

---

## Why calibration is not optional

A pepper's-ghost pyramid shows a **reflection**. Three things vary between
physical builds and none of them can be guessed in advance:

1. **Which screen edge maps to which face** — depends on how you set the
   pyramid down.
2. **Reflection parity** — depending on the face and how the sheet was cut,
   the reflected image may be mirrored. A mirrored view looks *almost* right,
   which is worse than looking obviously wrong: rotation appears to run
   backwards and text reads reversed.
3. **How big the views must be** — set by the pyramid's base width relative to
   the phone screen, which differs for every pyramid.

So each view carries its own rotation, mirror flags, scale and offset.

---

## Procedure

### 1. Turn on the test pattern

In the development UI, tick **test pattern**. Panel 4 switches to the
alignment marks, and so does the iPhone.

The pattern renders through the *real* four-camera pipeline — not as a 2D
overlay — so if the pattern aligns, the object will too.

It contains:

* a large cross through the centre
* the labels **FRONT**, **RIGHT**, **BACK**, **LEFT** on the correct sides
* a white centre point
* a ground grid
* numbered corners 1–4
* a slowly orbiting amber marker

### 2. Open the calibration panel

Click **Calibration**. Adjustments apply live and save automatically.

### 3. Global adjustments first

| Control | What it does | Adjust until |
|---------|--------------|--------------|
| **Global scale** | size of all four views | each view fills its pyramid face without spilling past the base |
| **Centre gap** | distance from screen centre to each view's inner edge | the four inner edges meet at the pyramid's apex |
| **Camera elevation** | how far *down onto* the object the virtual cameras look | the object looks natural from your actual viewing height |
| **Offset X / Y** | nudges the whole arrangement | the centre point sits under the pyramid apex |
| **Global rotation** | spins the whole arrangement | a face label lands on the face you call "front" |

**Camera elevation is the one people miss.** At 0° you see the object
edge-on; at 40° you are looking down at it from above. Match it to how high
above the table your eyes actually are. Default is 12°.

### 4. Per-view adjustments

For each of FRONT / RIGHT / BACK / LEFT:

1. **Rotation** — press 0/90/180/270 until that face's label reads
   right-way-up when you look at that face.
2. **Mirror X / Mirror Y** — if the label reads *backwards*, toggle mirror.
   Check the amber orbiting marker: it should sweep continuously around all
   four faces in one direction. If it appears to reverse at one face, that
   face needs a mirror toggle.
3. **Scale** — only if one face is a different size, which happens with
   hand-cut pyramids.
4. **Enabled** — untick to blank a face. Useful for isolating one view while
   diagnosing, and for three-sided pyramids.

### 5. Verify with the object

Untick **test pattern** and switch back to the atom (or the Arc Reactor).
Objects spin on their own, so watch that spin: all four views should turn
together and in the same direction. If one face appears to spin backwards,
that face's mirror setting is wrong.

Then pinch and drag to move the object. It should travel the same way on every
face — if one face moves the object in the opposite direction, that is the same
mirror problem.

### 6. Save

Calibration saves to `localStorage` automatically as you adjust.

**Important:** `localStorage` is per-origin *and* per-browser. Calibrating in
Chrome on the PC does **not** carry over to Safari on the iPhone — and the
iPhone is the one that matters. Calibrate on the phone, or use Copy/Paste JSON
to move settings across:

1. On the PC, click **Copy JSON** and copy the text.
2. On the iPhone, open the dev UI, **Calibration → Paste JSON**, paste, press
   **Paste JSON** again to apply.

Adding the page to your Home Screen preserves the same storage as Safari, so
calibration survives.

---

## Calibration file format

```json
{
  "version": 1,
  "pyramid": {
    "angleDegrees": 45,
    "cameraElevationDeg": 12,
    "gap": 0,
    "scale": 1,
    "rotation": 0,
    "offsetX": 0,
    "offsetY": 0,
    "background": "#000000"
  },
  "views": {
    "front": { "enabled": true, "rotation": 0,   "mirrorX": false, "mirrorY": false, "scale": 1, "offsetX": 0, "offsetY": 0 },
    "right": { "enabled": true, "rotation": 90,  "mirrorX": false, "mirrorY": false, "scale": 1, "offsetX": 0, "offsetY": 0 },
    "back":  { "enabled": true, "rotation": 180, "mirrorX": false, "mirrorY": false, "scale": 1, "offsetX": 0, "offsetY": 0 },
    "left":  { "enabled": true, "rotation": 270, "mirrorX": false, "mirrorY": false, "scale": 1, "offsetX": 0, "offsetY": 0 }
  }
}
```

A partial or older file is merged over the defaults, so hand-editing a single
field is safe. `rotation` is snapped to the nearest quarter turn on load.

`angleDegrees` records the physical face angle for your own notes; the
compositor does not consume it. `cameraElevationDeg` is the one that changes
the rendered image.

---

## Gesture tuning

Gesture thresholds are PC-side, in `pc/config/local.json` (create it; it is
gitignored and deep-merged over the defaults):

```json
{
  "gesture": {
    "pinch_on_ratio": 0.45,
    "pinch_off_ratio": 0.60,
    "translate_gain": 2.2,
    "spread_gain": 1.4,
    "scale_gain": 1.0,
    "active_region": [0.15, 0.85, 0.15, 0.85]
  }
}
```

| Setting | Raise it to… |
|---------|-------------|
| `pinch_on_ratio` | make pinch trigger more easily |
| `pinch_off_ratio` | make an engaged pinch harder to lose (must exceed `pinch_on_ratio`) |
| `translate_gain` | move the object further per centimetre of hand movement |
| `spread_gain` | get more zoom per centimetre of thumb-index spread |
| `scale_gain` | get more zoom per centimetre of two-hand separation |
| `active_region` | shrink toward `[0.3,0.7,0.3,0.7]` to need less hand travel |

These are ratios of **palm length**, not pixels, so they do not change as your
hand moves nearer or further from the camera.

Watch the live thumb–index readout in Panel 3 while pinching to pick numbers
that match your hand: the value with your hand open and the value pinched
bracket the range, and the two thresholds go inside it.
