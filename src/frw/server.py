"""Optional loopback HTTP adapter; the desktop uses Controller directly."""
from __future__ import annotations
import hmac, json, math, mimetypes, secrets, threading
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from . import __version__
from .control import Controller, ControlResult
from .runtime import Receiver

MAX_BODY = 131072


def _encode_body(data: object) -> bytes:
    if isinstance(data, (dict, list)):
        return json.dumps(data, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if isinstance(data, str):
        return data.encode('utf-8')
    if isinstance(data, bytes):
        return data
    raise TypeError('Unexpected response type')


def _finite_number(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('Expected a finite JSON number.')
    return value


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('Duplicate JSON field.')
    return fields


class ControlServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 64

    def __init__(self, address: tuple[str, int], receiver: Receiver, webroot: Path | str) -> None:
        if address[0] not in ('127.0.0.1', 'localhost'):
            raise ValueError('The control interface requires a loopback address.')
        super().__init__(address, Handler)
        self.receiver = receiver; self.settings = receiver.settings; self.webroot = Path(webroot)
        self.token = secrets.token_urlsafe(32)
        self.controller = Controller(receiver, self.schedule_shutdown)
        self.operation_lock = self.controller.operation_lock
        self._status_lock = threading.Lock()
        self._reading: Future[ControlResult] | None = None

    def read_status(self) -> ControlResult:
        """Share overlapping browser polls only; never retain a completed snapshot."""
        with self._status_lock:
            pending = self._reading
            if pending is None:
                self._reading = reading = Future[ControlResult]()
        if pending is not None:
            try:
                return pending.result(timeout=10)
            except TimeoutError:
                return ControlResult(503, {'error': 'Receiver status is taking too long.'})
        try:
            response = self.controller.execute('/api/status', 'GET')
            result = ControlResult(response.status, _encode_body(response.data), response.mime, response.filename)
        except Exception:
            result = ControlResult(500, b'{"error":"Receiver status unavailable."}')
        with self._status_lock:
            if self._reading is reading:
                self._reading = None
        reading.set_result(result)
        return result

    def after_write(self) -> None:
        with self._status_lock:
            self._reading = None

    def schedule_shutdown(self) -> None:
        threading.Thread(target=self.shutdown,daemon=True).start()
    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.server_port}/'

    def service_actions(self) -> None:
        tick = getattr(self.receiver, 'tick_api_data', None)
        if tick:
            tick()
        super().service_actions()

class Handler(BaseHTTPRequestHandler):
    server: ControlServer
    timeout = 10
    server_version = f'OmniRadar/{__version__}'
    def log_message(self, *args: object) -> None:
        pass

    def send_body(self, status: int, data: object, mime: str = 'application/json; charset=utf-8',
                  filename: str | None = None) -> None:
        try:
            data = _encode_body(data)
        except (TypeError, ValueError, RecursionError, OverflowError):
            status, mime, filename = 500, 'application/json; charset=utf-8', None
            data = b'{"error":"The local response could not be encoded."}'
        self.send_response(status)
        self.send_header('Content-Type',mime); self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; connect-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; style-src 'self'; script-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if filename: self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
        self.end_headers()
        try: self.wfile.write(data)
        except (ConnectionError,OSError): pass
    def allowed(self) -> bool:
        if self.headers.get('Host') not in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'):
            self.send_body(403,{'error':'Invalid local host.'}); return False
        origin = self.headers.get('Origin')
        if origin and origin not in (self.server.url.rstrip('/'),f'http://localhost:{self.server.server_port}'):
            self.send_body(403,{'error':'Cross-site requests are not allowed.'}); return False
        authorization = self.headers.get('Authorization', '')
        if not authorization.isascii() or not hmac.compare_digest(authorization, 'Bearer '+self.server.token):
            self.send_body(401,{'error':'Open the app using OmniRadar.exe to reconnect this browser.'}); return False
        return True
    def send_result(self, result: ControlResult) -> None:
        return self.send_body(result.status,result.data,result.mime,result.filename)
    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if not path.startswith('/api/'):
            files = {'/':'index.html','/app.js':'app.js','/map.js':'map.js','/details.js':'details.js','/details-window.js':'details-window.js','/style.css':'style.css',
                     '/airframes-catalog.js':'airframes-catalog.js','/airframes.js':'airframes.js',
                     '/airframes.css':'airframes.css',
                     '/acars.js':'acars.js','/acars.css':'acars.css',
                     '/console.js':'console.js','/console.css':'console.css',
                     '/details-popup.css':'details-popup.css',
                     '/aircraft-columns.js':'aircraft-columns.js','/aircraft-columns.css':'aircraft-columns.css',
                     '/workspace.js':'workspace.js','/workspace-windows.js':'workspace-windows.js',
                     '/workspace.css':'workspace.css',
                     '/workspace-theme.css':'workspace-theme.css',
                     '/receiver-views.js':'receiver-views.js','/receiver-views.css':'receiver-views.css',
                     '/api-data.js':'api-data.js',
                     '/radarcape-display.js':'radarcape-display.js',
                     '/vendor/leaflet/leaflet.js':'vendor/leaflet/leaflet.js',
                     '/vendor/leaflet/leaflet.css':'vendor/leaflet/leaflet.css'}
            if path not in files: return self.send_body(404,{'error':'Not found.'})
            target = self.server.webroot/files[path]
            content = target.read_bytes()
            if path == '/':
                content = content.replace(b'{{app_version}}', __version__.encode('ascii'))
            return self.send_body(200,content,mimetypes.guess_type(target.name)[0] or 'application/octet-stream')
        if self.allowed():
            if self.path == '/api/status':
                return self.send_result(self.server.read_status())
            return self.send_result(self.server.controller.execute(self.path,'GET'))
    def _finish_rejected_post(self) -> None:
        """Drain bounded in-flight bytes so a Windows close preserves the error response."""
        self.close_connection = True
        lengths = self.headers.get_all('Content-Length', [])
        if 'Transfer-Encoding' in self.headers or len(lengths) != 1 or not lengths[0].isdecimal():
            return
        try:
            size = int(lengths[0])
            if 0 < size <= MAX_BODY:
                self.connection.settimeout(0.25)
                self.rfile.read(size)
        except (OSError, ValueError):
            return

    def do_POST(self) -> None:
        if not self.allowed():
            self._finish_rejected_post()
            return
        if self.headers.get_content_type() != 'application/json':
            self.send_body(415,{'error':'Use JSON requests.'})
            self._finish_rejected_post()
            return
        lengths = self.headers.get_all('Content-Length', [])
        if 'Transfer-Encoding' in self.headers or len(lengths) != 1 or not lengths[0].isdecimal():
            return self.send_body(400, {'error': 'Use one Content-Length header.'})
        try:
            size = int(lengths[0])
            if not 0 <= size <= MAX_BODY: return self.send_body(413,{'error':'Request too large.'})
            body = self.rfile.read(size)
            if len(body) != size:
                return self.send_body(400, {'error': 'Incomplete JSON request.'})
            data = json.loads(body.decode('utf-8'), object_pairs_hook=_unique_fields,
                              parse_constant=_finite_number, parse_float=_finite_number)
            # JSON null is not equivalent to the native controller's omitted body.
            if not isinstance(data,dict): return self.send_body(400,{'error':'Request must be an object.'})
        except TimeoutError:
            return self.send_body(408, {'error': 'Request timed out.'})
        except (ValueError, RecursionError):
            return self.send_body(400, {'error': 'Use valid UTF-8 JSON with unique fields and finite numbers.'})
        try:
            result = self.server.controller.execute(urlsplit(self.path).path, 'POST', data)
        finally:
            self.server.after_write()
        return self.send_result(result)
