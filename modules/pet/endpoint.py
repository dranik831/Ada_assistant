"""Loopback-only URL commands; Tk consumes them from the queue on its own thread."""
import json
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from queue import Full
from threading import Thread
from urllib.parse import parse_qsl, urlsplit

from settings_store import _write

from . import DURATION_FIELDS, ENDPOINT, validate


DATA_FIELD = re.compile(
    r"\s*([a-z_]+)\s*=\s*(?:'((?:[^'\\]|\\['\\])*)'|"
    r'"((?:[^"\\]|\\["\\])*)"|([^;\s\'"=]+))\s*(?:;|$)'
)
TIMER_ALIASES = {'animation_ms': 'animation_duration_ms', 'text_ms': 'text_duration_ms'}


def parse_data(data):
    data = data.strip()
    if len(data) >= 2 and data[0] == data[-1] == '"':
        data = data[1:-1].strip()
    position = 0
    while position < len(data):
        match = DATA_FIELD.match(data, position)
        if match is None:
            raise ValueError('Invalid data parameter: expected name=value separated by semicolons.')
        key, single, double, bare = match.groups()
        if bare is None:
            value = re.sub(r'\\(.)', r'\1', single if single is not None else double)
        elif key == 'text':
            raise ValueError('Quote the text value inside data.')
        else:
            value = bare
        yield key, value
        position = match.end()


def parse_query(query):
    values = parse_qsl(query, keep_blank_values=True, strict_parsing=True, encoding='utf-8', errors='strict')
    if any(key == 'data' for key, _ in values):
        if len(values) != 1:
            raise ValueError('Use data on its own, without other URL parameters.')
        values = parse_data(values[0][1])
    payload = {}
    for key, value in values:
        key = TIMER_ALIASES.get(key, key)
        if key in payload:
            raise ValueError(f'Duplicate parameter: {key}.')
        if key in {'animation', 'text'}:
            payload[key] = value
        elif key in DURATION_FIELDS:
            payload[key] = int(value)
        else:
            raise ValueError(f'Unknown URL parameter: {key}.')
    return validate(payload)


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
            try:
                # BaseHTTPRequestHandler decodes the request line as Latin-1.
                path = urlsplit(self.path.encode('latin-1').decode('utf-8'))
            except UnicodeError:
                self.respond(400, {'error': 'URL must be UTF-8 encoded.'})
                return
            except ValueError:
                self.respond(400, {'error': 'Invalid URL.'})
                return
            if path.path == '/shutdown':
                commands.put_nowait(None)
                self.respond(202, {'ok': True})
                return
            if path.path not in ('/ada', '/ada/'):
                self.respond(404, {'error': 'Use /ada.'})
                return
            try:
                commands.put_nowait(parse_query(path.query))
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
