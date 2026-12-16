"""Isolated HTTPS listeners for mobile monitoring and scoped portfolio actions."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address, ip_network
from pathlib import Path
import re
import socket
from socketserver import TCPServer
import ssl
import stat
import threading

from .governance import remote_monitor_enabled, remote_snapshot
from .model import require
from .remote_monitor_page import ASSETS
from .store import encode


PRIVATE_NETWORKS = tuple(map(ip_network, (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
    "::1/128", "fc00::/7",
)))
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
CLIENT_TIMEOUT = 5
MAX_CONNECTIONS = 16


def private_address(value):
    """Accept literal unicast addresses from explicit private address ranges."""
    require(isinstance(value, str) and "%" not in value, "Use an unscoped private IP address")
    address = ip_address(value)
    require(any(address in network for network in PRIVATE_NETWORKS),
            "Use a loopback, private LAN or private VPN address")
    return address


def certificate_host(value, interface):
    """Return the URL host in the form used to check the HTTP authority."""
    if value is None:
        return f"[{interface}]" if interface.version == 6 else str(interface)
    require(isinstance(value, str) and len(value) <= 253, "Invalid TLS certificate host")
    try:
        address = ip_address(value)
    except ValueError:
        lowered = value.lower()
        require(all(DNS_LABEL.fullmatch(part) for part in lowered.split(".")),
                "Use a certificate DNS name or the bound IP address")
        return lowered
    require(address == interface, "A literal certificate IP must match the bound interface")
    return f"[{address}]" if address.version == 6 else str(address)


def _tls(cert, key):
    certificate = Path(cert).expanduser().resolve(strict=True)
    private_key = Path(key).expanduser().resolve(strict=True)
    key_stat = private_key.stat()
    require(certificate.is_file() and stat.S_ISREG(key_stat.st_mode)
            and not key_stat.st_mode & 0o077, "Use a regular certificate and a private TLS key")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(certificate), str(private_key), password=lambda: b"")
    return context


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, root, interface, port, peers, host, tls, handler):
        self.root = root
        self.peers = peers
        self.https_host = host
        self.tls = tls
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        if interface.version == 6:
            self.address_family = socket.AF_INET6
        super().__init__((str(interface), port), handler)

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        # HTTPServer's default binding performs a DNS lookup. Use the literal address.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    @property
    def authority(self):
        return self.https_host if self.server_port == 443 else f"{self.https_host}:{self.server_port}"

    @property
    def url(self):
        return f"https://{self.authority}"

    def verify_request(self, request, client_address):
        # The address is measured from the socket, never from a forwarding header.
        return ip_address(client_address[0]) in self.peers

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(CLIENT_TIMEOUT)
            with self.tls.wrap_socket(request, server_side=True) as connection:
                self.finish_request(connection, client_address)
        except OSError:
            pass
        finally:
            self.shutdown_request(request)
            self.slots.release()

    def handle_error(self, request, client_address):
        # Request headers and transport failures are excluded from runtime logs.
        pass


class _Handler(BaseHTTPRequestHandler):
    server_version = "Project-OS-Monitor"
    sys_version = ""

    def log_message(self, *_args):
        pass

    def _send(self, status, content, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "img-src 'self'; font-src 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(content)

    def _json(self, status, payload):
        self._send(status, encode(payload).encode("utf-8"), "application/json; charset=utf-8")

    def trusted_origin(self, *, api):
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        site = self.headers.get_all("Sec-Fetch-Site", [])
        allowed = {self.server.authority}
        if self.server.server_port == 443:
            allowed.add(f"{self.server.https_host}:443")
        return (len(hosts) == 1 and hosts[0].lower() in allowed and origins in ([], [self.server.url])
                and (not api or site in ([], ["none"], ["same-origin"])))

    def do_GET(self):
        target = self.requestline.split()[1]
        if not self.trusted_origin(api=target == "/api/monitor"):
            self._json(403, {"error": "Monitor origin denied"})
            return
        if target in ASSETS:
            content_type, content = ASSETS[target]
            self._send(200, content, content_type)
            return
        if target != "/api/monitor":
            self._json(404, {"error": "Monitor route unavailable"})
            return
        credentials = self.headers.get_all("Authorization", [])
        try:
            require(len(credentials) == 1, "Monitoring authorization required")
            result = remote_snapshot(self.server.root, credentials[0])
        except (OSError, KeyError, TypeError, ValueError):
            self._json(403, {"error": "Monitoring authorization required"})
        else:
            self._json(200, result)

    def _no_write(self):
        self._json(405, {"error": "Monitor accepts read requests only"})

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _no_write


class _PortfolioHandler(_Handler):
    path_prefix = "/api/portfolio"

    def do_GET(self):
        from .portfolio import remote_status

        if not self.trusted_origin(api=True):
            return self._json(403, {"error": "Portfolio origin denied"})
        if self.requestline.split()[1] != self.path_prefix:
            return self._json(404, {"error": "Portfolio route unavailable"})
        credentials = self.headers.get_all("Authorization", [])
        try:
            require(len(credentials) == 1, "Portfolio authorization required")
            result = remote_status(self.server.root, credentials[0])
        except (OSError, KeyError, TypeError, ValueError):
            self._json(403, {"error": "Portfolio authorization required"})
        else:
            self._json(200, result)

    def do_POST(self):
        from .commands import decode
        from .portfolio import REMOTE_ACTIONS, remote_action

        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,6}", lengths[0])
                or self.headers.get_all("Transfer-Encoding") or self.headers.get_all("Content-Encoding")):
            return self._json(400, {"error": "Invalid portfolio request framing"})
        size = int(lengths[0])
        if not 1 <= size <= 8192:
            return self._json(413, {"error": "Portfolio request exceeds its size limit"})
        if (len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/json"):
            return self._json(415, {"error": "Expected application/json"})
        try:
            body = self.rfile.read(size)
            require(len(body) == size, "Incomplete portfolio request")
        except (OSError, ValueError):
            return self._json(400, {"error": "Invalid portfolio request"})
        if not self.trusted_origin(api=True):
            return self._json(403, {"error": "Portfolio origin denied"})
        target = self.requestline.split()[1]
        action = target.removeprefix(self.path_prefix + "/")
        if action not in REMOTE_ACTIONS or target != f"{self.path_prefix}/{action}":
            return self._json(404, {"error": "Portfolio route unavailable"})
        credentials = self.headers.get_all("Authorization", [])
        if len(credentials) != 1:
            return self._json(403, {"error": "Portfolio authorization required"})
        try:
            payload = decode(body)
        except ValueError:
            return self._json(400, {"error": "Invalid portfolio request"})
        try:
            result = remote_action(self.server.root, credentials[0], action, payload)
        except (OSError, KeyError, TypeError, ValueError):
            self._json(403, {"error": "Portfolio request refused or held"})
        else:
            self._json(200, result)


def create_server(root, *, bind, peers, cert, key, host=None, port=8843, portfolio_actions=False):
    """Build exactly one private HTTPS surface for the selected root."""
    root = Path(root).resolve(strict=True)
    interface = private_address(bind)
    allowed = frozenset(private_address(peer) for peer in peers)
    require(1 <= len(allowed) <= 32 and all(peer.version == interface.version
            and peer.is_loopback == interface.is_loopback for peer in allowed),
            "Provide explicit peer IPs on the listener network family")
    require(type(port) is int and 0 <= port <= 65535, "Invalid monitoring port")
    authority = certificate_host(host, interface)
    if not portfolio_actions:
        require(remote_monitor_enabled(root), "Enable an unexpired monitoring bearer before serving")
    handler = _PortfolioHandler if portfolio_actions else _Handler
    return _Server(root, interface, port, allowed, authority, _tls(cert, key), handler)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="orbit remote-monitor", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Start a dedicated read-only HTTPS listener")
    serve.add_argument("--root", required=True, type=Path)
    serve.add_argument("--bind", required=True, metavar="PRIVATE_IP")
    serve.add_argument("--peer", action="append", required=True, metavar="PEER_IP")
    serve.add_argument("--host", metavar="CERTIFICATE_HOST")
    serve.add_argument("--port", type=int, default=8843)
    serve.add_argument("--cert", required=True, type=Path)
    serve.add_argument("--key", required=True, type=Path)
    serve.add_argument("--portfolio-actions", action="store_true",
                       help="Use the separate scoped portfolio API instead of the mobile monitor")
    args = parser.parse_args(argv)
    try:
        with create_server(args.root, bind=args.bind, peers=args.peer, cert=args.cert, key=args.key,
                           host=args.host, port=args.port, portfolio_actions=args.portfolio_actions) as server:
            print(server.url, flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except ValueError as error:
        parser.error(str(error))
    except OSError:
        parser.error("Unable to start monitor. Check the interface, port and TLS files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
