# Windows setup (Phase 1)

Verified end to end on the reference machine: Windows 11 Home, ASUS laptop,
RTX 3050 4 GB, 32 GB RAM, built-in `USB2.0 HD UVC WebCam`.

Everything below is copy-pasteable into **PowerShell**.

---

## 1. Python

MediaPipe publishes wheels for **CPython 3.9 – 3.12 only**. There is no
MediaPipe wheel for Python 3.13, so if 3.13 is your default `python`, the
install will fail with "no matching distribution". Check what you have:

```powershell
py -0p
```

On the reference machine this prints both a 3.13 (default) and a 3.11. We use
3.11 explicitly. If you have no 3.9–3.12, install **Python 3.11 (64-bit)** from
<https://www.python.org/downloads/release/python-3119/> and tick
*"Add python.exe to PATH"* during setup.

---

## 2. Create the virtual environment

```powershell
cd O:\A_Projects\hologram-system
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell refuses to run the activation script:

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

Confirm you are in the venv — the prompt gains a `(.venv)` prefix and:

```powershell
python --version      # must print 3.11.x
```

---

## 3. Install dependencies

```powershell
python -m pip install --upgrade pip setuptools wheel
python -m pip install -r pc\requirements.txt
```

This pulls `mediapipe`, and transitively `opencv-contrib-python`, `numpy`,
`protobuf`, `absl-py`, `matplotlib` and `sounddevice`. Roughly 200 MB.

> **Do not also `pip install opencv-python`.** It and `opencv-contrib-python`
> both provide the `cv2` module and will shadow each other unpredictably.

---

## 4. Download the MediaPipe model

The hand landmark model is a ~7.8 MB `.task` bundle. It is **not** committed to
the repo (`models/*.task` is gitignored).

```powershell
python pc\scripts\download_model.py
```

Direct URL, if you would rather fetch it manually into `models\hand_landmarker.task`:

```
https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task
```

---

## 5. Allow camera access

Windows blocks desktop apps from the webcam by default on some installs.

**Settings → Privacy & security → Camera** → turn on *Camera access* **and**
*Let desktop apps access your camera*.

Also close anything else holding the camera (Teams, Zoom, the Camera app,
OBS, Iriun) — UVC webcams allow exactly one consumer.

---

## 6. Verify the environment

```powershell
python pc\scripts\check_env.py
```

This checks the Python version, the three imports, the model file, which
camera indices/backends actually deliver frames, and whether the MediaPipe GPU
delegate can be constructed. Expected output ends with:

```
 RESULT: ready, with 1 warning(s).
```

The one warning is the GPU delegate — see
[architecture.md](architecture.md#gpu-acceleration-is-not-available-on-windows).
It is expected and does not block anything.

---

## 7. Run the automated self-test

No webcam pointing at a hand required — it drives the real async tracker over
a bundled reference image.

```powershell
python pc\scripts\selftest.py
```

Expected: `31 passed, 0 failed`.

---

## 8. Run the live hand tracker

```powershell
python pc\scripts\phase1_preview.py
```

A window opens showing the webcam feed with the hand skeleton drawn over it
and a telemetry HUD in the corner.

| Key | Action |
|-----|--------|
| `q` / `Esc` | quit |
| `l` | toggle landmark dots |
| `c` | toggle skeleton lines |
| `p` | toggle performance mode (no overlay drawing) |
| `s` | save a snapshot to `docs\phase1_snapshot.png` |

Useful flags:

```powershell
python pc\scripts\phase1_preview.py --camera-index 1 --backend msmf
python pc\scripts\phase1_preview.py --headless -d 15     # no window, print stats
python pc\scripts\phase1_preview.py --num-hands 1        # slightly faster
python pc\scripts\phase1_preview.py --no-flip            # disable mirroring
```

---

## Troubleshooting

### Capture sits at 7.5 fps instead of 30

This is auto-exposure, not the code. In a dim room the UVC driver lengthens the
sensor integration time and quarters the frame rate. The project ships with
manual exposure (`"auto_exposure": false, "exposure": -5.0`) precisely because
of this — measured on the reference machine, it is a straight 7.5 → 30 fps win
at *identical* image brightness.

If your room is bright and you would rather have auto-exposure, set
`"auto_exposure": true` in `pc/config/local.json` and accept the frame rate.

### The image is very dark / no hand is ever detected

Check the `brightness` line in the HUD. Below ~12/255 MediaPipe will struggle.

1. **Check for a physical privacy shutter on the webcam** — many ASUS laptops
   have a sliding cover. This is the most common cause of a black feed.
2. Turn on a light, or face a window.
3. Raise the exposure: `--` there is no flag, edit `pc/config/local.json`:
   `{"camera": {"exposure": -4}}` (brighter, but drops to ~16 fps).

### `Camera unavailable: could not open index 0`

Run `python pc\scripts\check_env.py` — it lists every index/backend that
actually works. Then set the working one in `pc/config/local.json`:

```json
{ "camera": { "index": 1, "backend": "msmf" } }
```

### `no matching distribution found for mediapipe`

You are on Python 3.13 (or 3.8-). Recreate the venv with `py -3.11 -m venv .venv`.

### `MediaPipe model missing`

Run `python pc\scripts\download_model.py`.

---

## Per-machine configuration

Never edit `pc/config/default.json` for machine-specific tweaks. Create
`pc/config/local.json` (gitignored) — it is deep-merged over the defaults:

```json
{
  "camera": { "index": 0, "backend": "dshow", "exposure": -5 },
  "mediapipe": { "num_hands": 2 },
  "debug": { "performance_mode": false }
}
```
