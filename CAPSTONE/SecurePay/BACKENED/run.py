import logging
import os
import threading

from werkzeug.debug import DebuggedApplication
from werkzeug.serving import make_server

from app import create_app

app = create_app()


def serve_loopback_dualstack(flask_app, *, port: int, debug: bool = False) -> None:
    """Serve Flask on both 127.0.0.1 and ::1 to avoid Windows localhost IPv6 fallback stalls."""
    wsgi_app = DebuggedApplication(flask_app, evalex=True) if debug else flask_app
    ipv4_server = make_server("127.0.0.1", port, wsgi_app, threaded=True)

    ipv6_server = None
    try:
        ipv6_server = make_server("::1", port, wsgi_app, threaded=True)
    except OSError as exc:
        logging.getLogger(__name__).warning(
            "IPv6 loopback listener (::1:%d) unavailable (%s); serving on 127.0.0.1:%d only.",
            port,
            type(exc).__name__,
            port,
        )

    if ipv6_server is not None:
        threading.Thread(target=ipv6_server.serve_forever, daemon=True).start()

    try:
        ipv4_server.serve_forever()
    finally:
        if ipv6_server is not None:
            ipv6_server.shutdown()
            ipv6_server.server_close()
        ipv4_server.server_close()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    debug_mode = bool(app.config.get("DEBUG", False))
    if debug_mode:
        from werkzeug._reloader import run_with_reloader

        run_with_reloader(lambda: serve_loopback_dualstack(app, port=port, debug=True))
    else:
        serve_loopback_dualstack(app, port=port, debug=False)
