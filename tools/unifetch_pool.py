"""Keep direct media range connections alive within one yt-dlp session."""
from http.client import HTTPConnection, HTTPSConnection, HTTPResponse, RemoteDisconnected
import threading
import urllib.request

from yt_dlp import YoutubeDL
from yt_dlp.networking import _urllib


class _RangeResponse(HTTPResponse):
    release = None

    def close(self):
        release, self.release = self.release, None
        try:
            super().close()
        finally:
            if release:
                # An early exit or truncated body must retire its socket.
                release(self.length == 0)


class _RangeHandler(urllib.request.BaseHandler):
    # After yt-dlp's proxy handler and before urllib forces Connection: close.
    handler_order = 490

    def __init__(self, native):
        self.native = native
        self.idle = []
        self.lock = threading.Lock()
        self.closed = False

    def close(self):
        with self.lock:
            self.closed = True
            for _, conn in self.idle:
                conn.close()
            self.idle.clear()

    def _take(self, key):
        with self.lock:
            for i in reversed(range(len(self.idle))):
                if self.idle[i][0] == key:
                    return self.idle.pop(i)[1]

    def _release(self, key, conn, complete):
        if complete and conn.sock is not None:
            with self.lock:
                if not self.closed and len(self.idle) < 16:
                    self.idle.append((key, conn))
                    return
        conn.close()

    def http_open(self, req):
        if (req.get_method() != "GET" or req.data is not None or not req.has_header("Range")
                or req.has_proxy() or req._tunnel_host or req.has_header("Ytdl-socks-proxy")
                or req.has_header("Proxy-authorization")
                or req.get_header("Connection", "keep-alive").lower() != "keep-alive"
                or req.get_header("Accept-encoding", "").lower() != "identity"):
            return None  # Continue through yt-dlp's ordinary opener.

        key = (req.type, req.host, req.timeout)
        headers = {k.title(): v for k, v in {**req.headers, **req.unredirected_hdrs}.items()}
        conn = self._take(key)
        while True:
            reused = conn is not None
            if not reused:
                secure = req.type == "https"
                conn = _urllib._create_http_connection(
                    HTTPSConnection if secure else HTTPConnection, self.native._source_address,
                    req.host, timeout=req.timeout, **({"context": self.native._context} if secure else {}))
                conn.response_class = _RangeResponse
            try:
                conn.request("GET", req.selector, headers=headers)
                response = conn.getresponse()
                break
            except (RemoteDisconnected, BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # A server can close an idle connection before the next GET.
                conn.close()
                if not reused:
                    raise
                conn = None
            except Exception:
                conn.close()
                raise

        response.url, response.msg = req.get_full_url(), response.reason
        if conn.sock is not None:
            if (response.status == 206 and response.length and not response.chunked
                    and len(response.headers.get_all("Content-Length", [])) == 1
                    and response.headers.get("Content-Encoding", "identity").lower() == "identity"):
                response.release = lambda complete: self._release(key, conn, complete)
            else:
                # Match urllib's handoff for redirects, errors and unframed bodies.
                conn.sock.close()
                conn.sock = None
        return response

    https_open = http_open


class _PooledUrllibRH(_urllib.UrllibRH):
    RH_KEY = _urllib.UrllibRH.RH_KEY

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._openers = threading.Lock()
        self._pools = []

    def _get_instance(self, **kwargs):
        with self._openers:
            return super()._get_instance(**kwargs)

    def _create_instance(self, **kwargs):
        opener = super()._create_instance(**kwargs)
        for native in opener.handlers:
            if isinstance(native, _urllib.HTTPHandler):
                pool = _RangeHandler(native)
                opener.add_handler(pool)
                self._pools.append(pool)
                break
        return opener

    def close(self):
        for pool in self._pools:
            pool.close()
        super().close()


class PooledYoutubeDL(YoutubeDL):
    def build_request_director(self, handlers, preferences=None):
        # Preserve yt-dlp's cookies, redirects, TLS setup and alternate backends.
        return super().build_request_director(
            (_PooledUrllibRH if h is _urllib.UrllibRH else h for h in handlers), preferences)
