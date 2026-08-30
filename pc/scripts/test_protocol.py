"""End-to-end WebSocket protocol test against a running server.

    python pc\\scripts\\serve.py --port 8137      (in one terminal)
    python pc\\scripts\\test_protocol.py --port 8137

Verifies the whole PC-side network path that the iPhone depends on:
handshake, the 60 Hz control stream, opt-in debug stream, ping/pong RTT,
object switching, and that message sizes are actually small.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aiohttp

passed = 0
failed = 0


def check(label: str, ok: bool, detail: str = "") -> bool:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [ OK ] {label}")
    else:
        failed += 1
        print(f"  [FAIL] {label}" + (f"\n         {detail}" if detail else ""))
    return ok


async def run(port: int, host: str) -> int:
    base = f"http://{host}:{port}"
    async with aiohttp.ClientSession() as session:

        print("\n[1] HTTP endpoints")
        async with session.get(f"{base}/api/status") as r:
            check("GET /api/status is 200", r.status == 200)
            status = await r.json()
        check("pipeline reports running", bool(status.get("running")),
              f"error={status.get('error')}")
        check("camera at or near 30 fps",
              status.get("camera_fps", 0) >= 25,
              f"got {status.get('camera_fps')}")
        check("object catalog is exposed", len(status.get("objects", [])) >= 2)

        async with session.get(f"{base}/") as r:
            body = await r.text()
            check("GET / serves the client bundle",
                  r.status == 200 and "<div id=\"app\">" in body)

        print("\n[2] WebSocket handshake")
        async with session.ws_connect(f"ws://{host}:{port}/ws") as ws:
            raw = await asyncio.wait_for(ws.receive_str(), timeout=5)
            hello = json.loads(raw)
            check("first message is hello", hello.get("t") == "hello", raw[:120])
            check("hello carries protocol version", hello.get("v") == 1)
            check("hello carries staleMs and sendHz",
                  "staleMs" in hello and "sendHz" in hello)
            check("hello lists objects", len(hello.get("objects", [])) >= 2)

            print("\n[3] Control stream")
            controls = []
            sizes = []
            deadline = time.perf_counter() + 4.0
            stats_seen = False
            while time.perf_counter() < deadline and len(controls) < 40:
                try:
                    raw = await asyncio.wait_for(ws.receive_str(), timeout=2)
                except asyncio.TimeoutError:
                    break
                msg = json.loads(raw)
                if msg.get("t") == "oc":
                    controls.append(msg)
                    sizes.append(len(raw))
                elif msg.get("t") == "stats":
                    stats_seen = True

            check("received object_control messages", len(controls) > 0,
                  f"got {len(controls)}")
            check("received stats messages", stats_seen)
            if controls:
                avg = sum(sizes) / len(sizes)
                check("control messages stay small (<250 bytes avg)", avg < 250,
                      f"avg {avg:.0f} bytes")
                print(f"         avg {avg:.0f} B, max {max(sizes)} B, "
                      f"{len(controls)} msgs")
                ts = [c["ts"] for c in controls]
                check("timestamps are strictly increasing",
                      all(b > a for a, b in zip(ts, ts[1:])),
                      "a client relying on stale-rejection would stall otherwise")
                required = {"t", "ts", "id", "ia", "g", "n"}
                check("every control has the required fields",
                      all(required <= set(c) for c in controls))
                idle = [c for c in controls if "r" not in c and "s" not in c]
                check("idle frames omit zero deltas", len(idle) > 0,
                      "zero fields should not be serialised")

            print("\n[4] Ping / pong")
            sent = time.perf_counter() * 1000
            await ws.send_str(json.dumps({"t": "ping", "cts": sent}))
            pong = None
            for _ in range(60):
                msg = json.loads(await asyncio.wait_for(ws.receive_str(), timeout=2))
                if msg.get("t") == "pong":
                    pong = msg
                    break
            check("pong received", pong is not None)
            if pong:
                check("pong echoes the client stamp", pong.get("cts") == sent)
                rtt = time.perf_counter() * 1000 - sent
                check("loopback RTT under 50 ms", rtt < 50, f"{rtt:.1f} ms")
                print(f"         loopback RTT {rtt:.2f} ms")

            print("\n[5] Debug stream is opt-in")
            got_debug = False
            for _ in range(30):
                msg = json.loads(await asyncio.wait_for(ws.receive_str(), timeout=2))
                if msg.get("t") == "hd":
                    got_debug = True
                    break
            check("no landmark stream before subscribing", not got_debug,
                  "the iPhone must never receive landmark payloads")

            await ws.send_str(json.dumps({"t": "subscribe", "debug": True}))
            debug_msg = None
            deadline = time.perf_counter() + 3.0
            while time.perf_counter() < deadline:
                msg = json.loads(await asyncio.wait_for(ws.receive_str(), timeout=2))
                if msg.get("t") == "hd":
                    debug_msg = msg
                    break
            check("landmark stream arrives after subscribing", debug_msg is not None)
            if debug_msg:
                check("debug carries frame dimensions",
                      debug_msg.get("w", 0) > 0 and debug_msg.get("h", 0) > 0)
                for hand in debug_msg.get("hands", []):
                    check("landmarks are a flat array of 63 numbers",
                          len(hand.get("lm", [])) == 63,
                          f"got {len(hand.get('lm', []))}")

            print("\n[6] Object switching")
            await ws.send_str(json.dumps({"t": "set_object", "object": "core"}))
            switched = None
            deadline = time.perf_counter() + 3.0
            while time.perf_counter() < deadline:
                msg = json.loads(await asyncio.wait_for(ws.receive_str(), timeout=2))
                if msg.get("t") == "object":
                    switched = msg
                    break
            check("object switch is broadcast", switched is not None
                  and switched.get("object") == "core")
            await ws.send_str(json.dumps({"t": "set_object", "object": "atom"}))

            print("\n[7] Bad input does not kill the connection")
            await ws.send_str("this is not json")
            await ws.send_str(json.dumps({"t": "nonsense", "x": 1}))
            await ws.send_str(json.dumps({"t": "set_object", "object": "does-not-exist"}))
            still_alive = False
            deadline = time.perf_counter() + 3.0
            while time.perf_counter() < deadline:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.receive_str(), timeout=2))
                except asyncio.TimeoutError:
                    break
                if msg.get("t") in ("oc", "stats"):
                    still_alive = True
                    break
            check("server keeps streaming after malformed input", still_alive)

        print("\n[8] Multiple clients")
        async with session.ws_connect(f"ws://{host}:{port}/ws") as a, \
                   session.ws_connect(f"ws://{host}:{port}/ws") as b:
            ha = json.loads(await asyncio.wait_for(a.receive_str(), timeout=5))
            hb = json.loads(await asyncio.wait_for(b.receive_str(), timeout=5))
            check("both clients get hello",
                  ha.get("t") == "hello" and hb.get("t") == "hello")
            got_a = got_b = False
            deadline = time.perf_counter() + 3.0
            while time.perf_counter() < deadline and not (got_a and got_b):
                if not got_a:
                    m = json.loads(await asyncio.wait_for(a.receive_str(), timeout=2))
                    got_a = m.get("t") == "oc"
                if not got_b:
                    m = json.loads(await asyncio.wait_for(b.receive_str(), timeout=2))
                    got_b = m.get("t") == "oc"
            check("both clients receive the control stream", got_a and got_b)

        async with session.get(f"{base}/api/status") as r:
            after = await r.json()
        check("server counted the packets it sent",
              after.get("packets_sent", 0) > 0,
              f"packets_sent={after.get('packets_sent')}")

    print("\n" + "=" * 62)
    print(f" {passed} passed, {failed} failed")
    print("=" * 62)
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    print("=" * 62)
    print(f" Protocol test against {args.host}:{args.port}")
    print("=" * 62)
    try:
        return asyncio.run(run(args.port, args.host))
    except aiohttp.ClientConnectorError:
        print(f"\n[FAIL] Could not connect to {args.host}:{args.port}.")
        print("       Start the server first:  python pc\\scripts\\serve.py")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
