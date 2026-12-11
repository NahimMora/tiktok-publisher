import socket

import uvicorn

from server import PORT, app


if __name__ == "__main__":
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=PORT, proxy_headers=False, log_config=None,
        access_log=False, timeout_keep_alive=5, timeout_graceful_shutdown=10,
    ))
    app.state.stop = lambda: setattr(server, "should_exit", True)
    with socket.socket() as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", PORT))
        listener.set_inheritable(True)
        server.run(sockets=[listener])
