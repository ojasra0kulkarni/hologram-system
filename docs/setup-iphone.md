# iPhone setup

The iPhone is a **display only**. It runs no computer vision, uses no camera,
and needs no internet after the page has loaded.

---

## 1. Same network

Put the iPhone and the PC on the same Wi-Fi network.

> **Phone hotspot works too**, and is often better. If the PC is tethered to
> the iPhone's hotspot, both are on the same subnet and the hop count is
> lower. The reference machine's LAN address `172.20.10.2` is a hotspot
> address.
>
> What does **not** work: "guest" or "public" Wi-Fi networks, hotel Wi-Fi, and
> many university networks. These enable *AP isolation*, which blocks
> device-to-device traffic. The phone will load nothing and time out. If that
> happens, use the hotspot.

## 2. Start the PC server

```powershell
cd O:\A_Projects\hologram-system
.\.venv\Scripts\Activate.ps1
python pc\scripts\serve.py
```

It prints the address to use:

```
  PC development UI :  http://localhost:8080/
  iPhone hologram   :  http://192.168.1.42:8080/?mode=hologram
```

## 3. Allow it through Windows Firewall

The first run pops a Windows Defender dialog. Tick **Private networks** and
allow. If you dismissed it, add the rule manually — **run PowerShell as
Administrator**:

```powershell
New-NetFirewallRule -DisplayName "Hologram System" -Direction Inbound `
  -Protocol TCP -LocalPort 8080 -Action Allow -Profile Private
```

To check whether the port is actually reachable, from the PC:

```powershell
Test-NetConnection -ComputerName 192.168.1.42 -Port 8080
```

## 4. Open it in Safari

Type the address exactly, including `http://` and the port:

```
http://192.168.1.42:8080/
```

Safari will try to search rather than navigate if you omit `http://`.

Tap **Enter hologram mode**.

## 5. Add to Home Screen (recommended)

iPhone Safari's Fullscreen API is unreliable — it is flag-gated and buggy on
iPhone even in current versions, which is why this app does not depend on it.
The reliable way to get a genuinely chrome-free display is:

1. Tap the **Share** button.
2. **Add to Home Screen**.
3. Launch from the new icon.

That runs it as a standalone web app: no address bar, no toolbar, black status
bar. This is the recommended way to run the hologram.

## 6. Screen settings

* **Settings → Display & Brightness → Auto-Lock → Never** — the app requests a
  wake lock, but that needs iOS 16.4+ and can be refused (for example in Low
  Power Mode). Auto-Lock Never is the guarantee.
* Turn brightness **up**. The pyramid reflects emitted light; a dim screen
  produces a dim hologram.
* Turn **True Tone** and **Night Shift** off — they tint the output and make
  colour calibration inconsistent.

## 7. Under the pyramid

1. Lay the phone flat, screen up.
2. Centre the pyramid over the middle of the screen.
3. Work in a dark room. Ambient light washes out a pepper's-ghost image more
   than anything else you can control.
4. Follow [calibration.md](calibration.md) to align the four views.

## 8. Exiting hologram mode

* **Triple-tap** anywhere on the screen, or
* tap the faint **exit** button at the bottom.

Both return to the development UI. The exit control is deliberately
low-contrast so it does not glow in the acrylic.

---

## Troubleshooting

### Safari cannot open the page / connection timed out

1. Confirm both devices are on the same network (Settings → Wi-Fi, check the
   network name matches).
2. Try the **hotspot** approach — the most common cause is AP isolation on a
   guest network.
3. Check the firewall rule from step 3.
4. Confirm the PC's IP has not changed. DHCP leases expire; re-read the
   address the server prints.

### Page loads but says "connecting…" forever

The HTTP page loaded, so the WebSocket is being blocked separately. Usually
this is a firewall rule allowing the port for one profile only. The client
retries with exponential backoff indefinitely — it will connect on its own the
moment the path opens.

### Hologram renders but nothing moves

Check the PC console for `[FAIL] Camera unavailable`. The renderer works
independently of the camera, so the object will sit there animating idly with
no hand input. Run `python pc\scripts\check_env.py`.

### Black screen

Check Settings → Apps → Safari → Advanced and confirm WebGL is not disabled.
The app shows an explicit "WebGL unavailable" card rather than a black screen
if the context cannot be created, so a truly black screen usually means the
page did not load at all.

### The image is dim

This is almost always the room, not the phone. Pepper's ghost is a
half-silvered reflection: it competes with every other light source. Turn the
lights off.
