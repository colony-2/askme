"""Local server entry point with cooperative shutdown for SSE and model requests."""
import argparse
import asyncio
import logging
import os
import signal
import threading
from pathlib import Path

import uvicorn

from .main import app, stop_services


class LocalServer(uvicorn.Server):
    shutdown_timer = None

    def handle_exit(self, sig, frame):
        # Start a wall-clock deadline before touching asyncio. DNS resolver
        # threads, a stuck transport, or cancellation-resistant tasks can outlive
        # graceful HTTP shutdown and even asyncio.run's executor cleanup.
        if self.shutdown_timer is not None:
            self.force_stop(sig)
        self.shutdown_timer = threading.Timer(6, self.force_stop, args=(sig,))
        self.shutdown_timer.daemon = True
        self.shutdown_timer.start()
        logging.getLogger('synthesis').info('shutdown_requested signal=%s deadline_seconds=6', sig)
        super().handle_exit(sig, frame)

    @staticmethod
    def force_stop(sig):
        try:
            os.write(2, b'Shutdown deadline reached or second interrupt received; exiting. Saved work will recover on restart.\n')
        except OSError:
            pass
        os._exit(128 + int(sig))

    async def shutdown(self, sockets=None):
        # Uvicorn drains HTTP connections BEFORE calling ASGI lifespan shutdown.
        # An endless SSE response would therefore prevent lifespan from running.
        # Stop our streams and generation tasks first, keeping SQLite open until
        # the normal lifespan finalizer has finished handling HTTP requests.
        logging.getLogger('synthesis').info('shutdown_stage=stop_streams_and_generation')
        cleanup = asyncio.create_task(stop_services(app))
        done, _ = await asyncio.wait({cleanup}, timeout=2)
        if not done:
            logging.getLogger('synthesis').warning('shutdown_stage=service_timeout; continuing HTTP drain')
            cleanup.cancel()
        logging.getLogger('synthesis').info('shutdown_stage=drain_http')
        await super().shutdown(sockets)


def main():
    parser = argparse.ArgumentParser(description='Run Refine locally; Ctrl-C saves progress and shuts down.')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--log-level', choices=['critical', 'error', 'warning', 'info', 'debug', 'trace'], default='info')
    parser.add_argument('--log-file', help='Append application and HTTP logs directly to this file (no tee required).')
    args = parser.parse_args()
    server = LocalServer(uvicorn.Config(app, host=args.host, port=args.port, log_level=args.log_level,
                                       timeout_graceful_shutdown=3))
    if args.log_file:
        path = Path(args.log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(path)
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        for logger in (logging.getLogger(), logging.getLogger('uvicorn'), logging.getLogger('uvicorn.access')):
            logger.addHandler(handler)
    try:
        server.run()
    except KeyboardInterrupt:
        # Uvicorn re-raises captured SIGINT after graceful cleanup. It is a
        # normal CLI exit, not an application error requiring a traceback.
        pass
    finally:
        if server.shutdown_timer is not None:
            server.shutdown_timer.cancel()


if __name__ == '__main__':
    main()
