"""Tailscale Serve backend. No access to credentials, Google or the journal."""

import os
import socket
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

SITE = Path(__file__).parent / "site"
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
}


def exchange(frame, path="/ipc/pickup.sock"):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(10)
        client.connect(path)
        client.sendall(frame + b"\n")
        with client.makefile("rb") as stream:
            return stream.read(257)


def application(origin, login, send=exchange):
    if not login or not origin.startswith("https://"):
        raise ValueError("Missing pickup identity or origin")

    async def page(request):
        name = request.url.path[1:] or "index.html"
        media = {
            "index.html": "text/html",
            "pickup.js": "text/javascript",
            "pickup.css": "text/css",
        }
        return Response(
            (SITE / name).read_bytes(), media_type=media[name], headers=HEADERS
        )

    async def pickup(request):
        headers = request.headers
        required = {
            "tailscale-user-login": login,
            "origin": origin,
            "content-type": "application/json",
            "x-gamcp-pickup": "reveal",
        }
        if (
            any(headers.getlist(k) != [v] for k, v in required.items())
            or request.url.query
        ):
            return Response(status_code=403, headers=HEADERS)
        frame = bytearray()
        async for chunk in request.stream():
            if len(frame) + len(chunk) > 2047:
                return Response(status_code=413, headers=HEADERS)
            frame.extend(chunk)
        if b"\n" in frame or not frame:
            return Response(status_code=400, headers=HEADERS)
        from starlette.concurrency import run_in_threadpool

        try:
            result = await run_in_threadpool(send, bytes(frame))
        except OSError:
            return Response(status_code=503, headers=HEADERS)
        if len(result) != 256:
            return Response(status_code=409, headers=HEADERS)
        return Response(result, media_type="application/octet-stream", headers=HEADERS)

    return Starlette(
        routes=[
            Route("/", page),
            Route("/pickup.js", page),
            Route("/pickup.css", page),
            Route("/reveal", pickup, methods=["POST"]),
        ]
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        application(os.environ["PICKUP_ORIGIN"], os.environ["PICKUP_LOGIN"]),
        host="0.0.0.0",
        port=8080,
        access_log=False,
        proxy_headers=False,
    )
