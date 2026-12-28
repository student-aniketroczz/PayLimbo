"""Small helpers for running several web servers inside one program."""
import os
import socket
import threading
import time

import httpx
import uvicorn

# trust_env=False: ignore any system proxy, because we only talk to this computer.
http = httpx.Client(timeout=20, trust_env=False)


def start_server(app, port=0):
    """Start a web app in the background. Returns its address. Port 0 means "any free port"."""
    # Naming TCP here lets the server send small replies at once (otherwise each waits about 40 ms).
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    if os.name != "nt":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # allow a quick restart
    sock.bind(("127.0.0.1", port))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True).start()
    deadline = time.time() + 10
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("A PayLimbo server did not start within 10 seconds.")
        time.sleep(0.01)
    return f"http://127.0.0.1:{sock.getsockname()[1]}"
