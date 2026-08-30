"""aiohttp server: static client, WebSocket control channel, dev-UI camera feed.

Why aiohttp and not FastAPI: the brief warns against putting HTTP overhead in
the real-time path. The real-time path here is a WebSocket, and aiohttp serves
both the static bundle and the socket from one port with no ASGI layer, no
pydantic validation on the hot path, and one dependency. FastAPI would add a
stack we would then have to route around.

The broadcast task samples the pipeline's latest state at `send_hz`. It does
not consume a queue -- if the pipeline produced three frames since the last
tick, two are simply never sent. That is the correct behaviour for a control
stream: the newest hand position is the only one that matters.

The MJPEG endpoint is **development only**. The iPhone never touches it; it
exists so the PC dev UI can show Panel 1. Video is never sent to the phone.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Optional, Set

import cv2
from aiohttp import WSMsgType, web

from ..config import REPO_ROOT, Config
from ..interaction.types import InteractionKind
from ..networking import protocol as P
from ..pipeline import Pipeline

log = logging.getLogger(__name__)

OBJECT_CATALOG = [
    {"id": "atom", "name": "Atom"},
    {"id": "core", "name": "Holographic Core"},
    {"id": "arcreactor", "name": "Arc Reactor"},
]


class Hub:
    """Tracks connected clients and what each has subscribed to."""

    def __init__(self) -> None:
        self.sockets: Set[web.WebSocketResponse] = set()
        self.wants_debug: Set[web.WebSocketResponse] = set()
        self.sent = 0
        self.object_id = "atom"

    def add(self, ws: web.WebSocketResponse) -> None:
        self.sockets.add(ws)

    def remove(self, ws: web.WebSocketResponse) -> None:
        self.sockets.discard(ws)
        self.wants_debug.discard(ws)

    async def broadcast(self, payload: str, only: Optional[Set] = None) -> None:
        targets = self.sockets if only is None else (self.sockets & only)
        if not targets:
            return
        dead = []
        for ws in list(targets):
            if ws.closed:
                dead.append(ws)
                continue
            try:
                await ws.send_str(payload)
                self.sent += 1
            except (ConnectionResetError, RuntimeError):
                dead.append(ws)
        for ws in dead:
            self.remove(ws)


def local_ip() -> str:
    """Best-effort LAN address. No packet is actually sent to 8.8.8.8 -- a
    UDP connect just makes the OS pick the outbound interface."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# ------------------------------------------------------------------ routes

async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    hub: Hub = request.app["hub"]
    cfg: Config = request.app["cfg"]
    ws = web.WebSocketResponse(heartbeat=cfg.network.ping_interval_s)
    await ws.prepare(request)
    hub.add(ws)
    peer = request.remote
    log.info("client connected: %s (%d total)", peer, len(hub.sockets))

    await ws.send_str(P.encode(P.hello(
        hub.object_id, OBJECT_CATALOG,
        cfg.network.stale_packet_ms, cfg.network.send_hz)))

    try:
        async for msg in ws:
            if msg.type is not WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except json.JSONDecodeError:
                continue
            kind = data.get("t")
            if kind == "ping":
                await ws.send_str(P.encode(P.pong(data.get("cts"))))
            elif kind == "subscribe":
                if data.get("debug"):
                    hub.wants_debug.add(ws)
                else:
                    hub.wants_debug.discard(ws)
            elif kind == "set_object":
                obj = str(data.get("object", "atom"))
                if any(o["id"] == obj for o in OBJECT_CATALOG):
                    hub.object_id = obj
                    await hub.broadcast(P.encode(
                        {"t": "object", "ts": P.now_ms(), "object": obj}))
    finally:
        hub.remove(ws)
        log.info("client disconnected: %s (%d left)", peer, len(hub.sockets))
    return ws


async def status_handler(request: web.Request) -> web.Response:
    pipeline: Pipeline = request.app["pipeline"]
    hub: Hub = request.app["hub"]
    st = asdict(pipeline.status())
    st["clients"] = len(hub.sockets)
    st["packets_sent"] = hub.sent
    st["object"] = hub.object_id
    st["objects"] = OBJECT_CATALOG
    return web.json_response(st)


async def mjpeg_handler(request: web.Request) -> web.StreamResponse:
    """Camera feed for the PC development UI only. Never used by the iPhone."""
    pipeline: Pipeline = request.app["pipeline"]
    response = web.StreamResponse(status=200, headers={
        "Content-Type": "multipart/x-mixed-replace; boundary=frame",
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "Pragma": "no-cache",
    })
    await response.prepare(request)
    quality = [int(cv2.IMWRITE_JPEG_QUALITY), 70]
    try:
        while True:
            frame = pipeline.latest_frame_bgr()
            if frame is not None:
                ok, buf = cv2.imencode(".jpg", frame, quality)
                if ok:
                    await response.write(
                        b"--frame\r\nContent-Type: image/jpeg\r\n"
                        b"Content-Length: " + str(len(buf)).encode() +
                        b"\r\n\r\n" + buf.tobytes() + b"\r\n")
            # 20 fps is plenty for a debug panel and leaves the CPU to the
            # thing that actually matters.
            await asyncio.sleep(0.05)
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    return response


# --------------------------------------------------------------- broadcast

async def broadcast_task(app: web.Application) -> None:
    """Sample pipeline state at send_hz and push it to every client."""
    cfg: Config = app["cfg"]
    pipeline: Pipeline = app["pipeline"]
    hub: Hub = app["hub"]

    period = 1.0 / max(1.0, cfg.network.send_hz)
    idle_period = 1.0 / max(0.5, cfg.network.idle_send_hz)
    last_seq = -1
    last_sent = 0.0
    stats_period = 1.0 / max(0.5, cfg.diagnostics.stats_hz)
    last_stats = 0.0

    try:
        while True:
            await asyncio.sleep(period)
            if not hub.sockets:
                continue

            now = asyncio.get_running_loop().time()
            frame, seq = pipeline.latest_interaction()
            if frame is None:
                continue

            is_new = seq != last_seq
            cmd = frame.command
            # Send on new state, or at the idle heartbeat rate so the client
            # can distinguish "nothing is happening" from "the link died".
            if not is_new and (now - last_sent) < idle_period:
                continue
            last_seq = seq
            last_sent = now

            primary = frame.gestures[0] if frame.gestures else None
            oc = P.ObjectControl(
                timestamp=P.stamp_from_ns(frame.capture_ns),
                frame_id=frame.frame_id,
                interaction=cmd.kind.value,
                rotation_delta=cmd.rotation_delta,
                scale_delta=cmd.scale_delta,
                position_delta=cmd.position_delta,
                confidence=cmd.confidence,
                gesture=primary.kind.value if primary else "none",
                pinch=primary.pinch if primary else 1.0,
                hands=len(frame.gestures),
                target=cmd.target,
            )
            await hub.broadcast(P.encode(oc.to_wire()))

            if hub.wants_debug:
                tracking = pipeline.latest_tracking()
                if tracking is not None:
                    hd = P.HandDebug(
                        timestamp=P.stamp_from_ns(tracking.stamps.capture_ns),
                        frame_id=tracking.frame_id,
                        width=tracking.frame_width,
                        height=tracking.frame_height,
                        hands=[P.hand_to_wire(h) for h in tracking.hands],
                    )
                    await hub.broadcast(P.encode(hd.to_wire()),
                                        only=hub.wants_debug)

            if (now - last_stats) >= stats_period:
                last_stats = now
                st = asdict(pipeline.status())
                st["clients"] = len(hub.sockets)
                await hub.broadcast(P.encode(P.stats(st)))
    except asyncio.CancelledError:
        pass


# ------------------------------------------------------------------ wiring

async def _on_startup(app: web.Application) -> None:
    app["broadcast"] = asyncio.create_task(broadcast_task(app))


async def _on_cleanup(app: web.Application) -> None:
    task = app.get("broadcast")
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    for ws in list(app["hub"].sockets):
        await ws.close(code=1001, message=b"server shutdown")
    app["pipeline"].stop()


def build_app(cfg: Config, pipeline: Pipeline) -> web.Application:
    app = web.Application()
    app["cfg"] = cfg
    app["pipeline"] = pipeline
    app["hub"] = Hub()

    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/api/status", status_handler)
    app.router.add_get("/api/camera.mjpg", mjpeg_handler)

    # 3D model assets. Kept out of the client bundle deliberately: a 20 MB GLB
    # inside the JS bundle would be parsed by the bundler on every build and
    # re-downloaded whenever any code changed. Served as a plain static file it
    # is cached by the browser independently of the app.
    models_dir = REPO_ROOT / "models"
    if models_dir.exists():
        app.router.add_static("/models", models_dir, show_index=False)
        log.info("Serving models from %s", models_dir)

    dist = cfg.network.resolved_client_dist()
    if dist.exists():
        async def index(_request: web.Request) -> web.FileResponse:
            return web.FileResponse(dist / "index.html")

        app.router.add_get("/", index)
        app.router.add_static("/", dist, show_index=False)
        log.info("Serving client bundle from %s", dist)
    else:
        async def missing(_request: web.Request) -> web.Response:
            return web.Response(
                status=503,
                content_type="text/html",
                text=(
                    "<h1>Client bundle not built</h1>"
                    f"<p>Expected <code>{dist}</code>.</p>"
                    "<p>Run:</p><pre>cd client\nnpm install\nnpm run build</pre>"
                ),
            )
        app.router.add_get("/", missing)
        log.warning("Client bundle missing at %s -- serving a build hint page", dist)

    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    return app
