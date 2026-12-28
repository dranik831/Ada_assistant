"""Loopback-only URL commands; Tk consumes them from the queue on its own thread."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from queue import Full
from threading import Thread
from urllib.parse import parse_qsl, urlsplit

from settings_store import _write

from . import ENDPOINT, validate


def serve(commands, port):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(1)
            super().setup()

        def log_message(self, *_):
            pass

        def respond(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            self.respond(405, {'error': 'Use GET /ada with URL parameters.'})

        def do_GET(self):
            path = urlsplit(self.path)
            if path.path == '/shutdown':
                commands.put_nowait(None)
                self.respond(202, {'ok': True})
                return
            if path.path not in ('/ada', '/ada/'):
                self.respond(404, {'error': 'Use /ada.'})
                return
            try:
                values = parse_qsl(path.query, keep_blank_values=True,
                                   strict_parsing=True, encoding='utf-8', errors='strict')
                if len({key for key, _ in values}) != len(values):
                    raise ValueError('Duplicate URL parameter.')
                payload = {}
                for key, value in values:
                    if key in {'animation', 'text'}:
                        payload[key] = value
                    elif key in {'duration_ms', 'animation_duration_ms', 'text_duration_ms'}:
                        payload[key] = int(value)
                    else:
                        raise ValueError(f'Unknown URL parameter: {key}.')
                commands.put_nowait(validate(payload))
            except (UnicodeDecodeError, UnicodeEncodeError):
                self.respond(400, {'error': 'URL must be UTF-8 encoded.'})
            except (TypeError, ValueError) as exc:
                self.respond(400, {'error': str(exc)})
            except Full:
                self.respond(503, {'error': 'Command queue is full.'})
            else:
                self.respond(202, {'ok': True})

    server = HTTPServer(('127.0.0.1', port), Handler)
    try:
        _write(ENDPOINT, json.dumps({'port': server.server_port}))
    except OSError:
        server.server_close()
        raise
    Thread(target=server.serve_forever, kwargs={'poll_interval': .1}, daemon=True).start()
    return server
