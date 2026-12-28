"""Loopback-only commands; Tk consumes them from the queue on its own thread."""
import hmac
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from queue import Full
from threading import Thread

from settings_store import _write

from . import ENDPOINT, validate


def serve(commands, port, launch_id):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(1)
            super().setup()

        def log_message(self, *_):
            pass

        def respond(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path not in ('/pet', '/shutdown'):
                self.respond(404, {'error': 'Unknown endpoint.'})
                return
            auth = self.headers.get('Authorization', '').encode()
            if not hmac.compare_digest(auth, f'Bearer {token}'.encode()):
                self.respond(401, {'error': 'Invalid token.'})
                return
            try:
                if self.path == '/shutdown':
                    commands.put_nowait(None)
                    self.respond(202, {'ok': True})
                    return
                size = int(self.headers.get('Content-Length', '0'))
                if not 1 <= size <= 8192:
                    raise ValueError('Invalid request size.')
                body = self.rfile.read(size).decode('utf-8-sig')
                commands.put_nowait(validate(json.loads(body)))
            except UnicodeDecodeError:
                self.respond(400, {'error': 'Send JSON encoded as UTF-8.'})
            except ValueError as exc:
                self.respond(400, {'error': str(exc)})
            except Full:
                self.respond(503, {'error': 'Command queue is full.'})
            else:
                self.respond(202, {'ok': True})

    server = HTTPServer(('127.0.0.1', port), Handler)
    try:
        _write(ENDPOINT, json.dumps({'port': server.server_port, 'token': token, 'launch_id': launch_id}))
    except OSError:
        server.server_close()
        raise
    Thread(target=server.serve_forever, kwargs={'poll_interval': .1}, daemon=True).start()
    return server
