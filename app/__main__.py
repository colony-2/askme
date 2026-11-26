"""Local server entry point with cooperative shutdown for SSE and model requests."""
import argparse

import uvicorn

from .main import app, stop_services


class LocalServer(uvicorn.Server):
    async def shutdown(self, sockets=None):
        # Uvicorn drains HTTP connections BEFORE calling ASGI lifespan shutdown.
        # An endless SSE response would therefore prevent lifespan from running.
        # Stop our streams and generation tasks first, keeping SQLite open until
        # the normal lifespan finalizer has finished handling HTTP requests.
        await stop_services(app)
        await super().shutdown(sockets)


def main():
    parser = argparse.ArgumentParser(description='Run Refine locally; Ctrl-C saves progress and shuts down.')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--log-level', choices=['critical', 'error', 'warning', 'info', 'debug', 'trace'], default='info')
    args = parser.parse_args()
    server = LocalServer(uvicorn.Config(app, host=args.host, port=args.port, log_level=args.log_level,
                                       timeout_graceful_shutdown=3))
    try:
        server.run()
    except KeyboardInterrupt:
        # Uvicorn re-raises captured SIGINT after graceful cleanup. It is a
        # normal CLI exit, not an application error requiring a traceback.
        pass


if __name__ == '__main__':
    main()
