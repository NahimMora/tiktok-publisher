import socket

import uvicorn

from server import app


if __name__ == "__main__":
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=8787, proxy_headers=False,
        access_log=False, timeout_keep_alive=3, timeout_graceful_shutdown=10,
    ))
    app.state.stop = lambda: setattr(server, "should_exit", True)
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 8787))
        listener.set_inheritable(True)
        server.run(sockets=[listener])
