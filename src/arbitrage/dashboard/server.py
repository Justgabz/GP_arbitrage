"""Server HTTP locale della dashboard, basato solo sulla standard library."""

from __future__ import annotations

import json
import logging
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from arbitrage.core.config import Config, ConfigError
from arbitrage.dashboard.service import DashboardError, DashboardService

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
CSP = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        service: DashboardService,
        static_dir: Path,
    ) -> None:
        self.service = service
        self.static_dir = Path(static_dir)
        super().__init__(address, DashboardHandler)


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "ArbitrageDashboard/1.0"
    server: DashboardServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        logger.debug("%s - %s", self.address_string(), format % args)

    # ------------------------------------------------------------------ routing
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            if path.startswith("/api/"):
                payload = self._api_get(path, parse_qs(parsed.query, keep_blank_values=True))
                self._send_json(payload)
            else:
                self._send_static(path)
        except DashboardError as exc:
            self._send_json({"error": str(exc)}, status=exc.status)
        except ConfigError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except (ValueError, OSError) as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception:  # pragma: no cover - rete o disco
            logger.exception("Errore non gestito nella dashboard")
            self._send_json(
                {"error": "Errore interno della dashboard. Controlla il terminale."},
                status=500,
            )

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path.rstrip("/") or "/"
        try:
            body = self._read_json()
            if path == "/api/export":
                payload = self.server.service.create_export(body.get("market"))
            elif path == "/api/backup":
                payload = self.server.service.create_backup()
            elif path == "/api/config":
                payload = self.server.service.save_configuration(body)
            elif path == "/api/business/purchase":
                payload = self.server.service.record_purchase(body)
            elif path == "/api/business/sale":
                payload = self.server.service.record_sale(body)
            elif path == "/api/business/expense":
                payload = self.server.service.record_expense(body)
            elif path == "/api/scan":
                payload = self.server.service.start_scan(
                    body.get("market"),
                    body.get("input", ""),
                    body.get("options") or {},
                )
            elif path == "/api/candidates/load":
                if body.get("all") or body.get("all_files"):
                    payload = self.server.service.read_all_candidate_codes(
                        body.get("market")
                    )
                else:
                    payload = {
                        "content": self.server.service.read_candidate_file(
                            body.get("name", ""), body.get("market")
                        )
                    }
            elif path == "/api/scan/cancel":
                payload = self.server.service.cancel_scan()
            elif path == "/api/harvest":
                payload = self.server.service.start_harvest(body)
            elif path == "/api/harvest/sync-files":
                payload = self.server.service.sync_candidate_files(body)
            elif path == "/api/harvest/cancel":
                payload = self.server.service.cancel_harvest()
            else:
                raise DashboardError("Endpoint non trovato", status=404)
            self._send_json(payload)
        except DashboardError as exc:
            self._send_json({"error": str(exc)}, status=exc.status)
        except ConfigError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except (ValueError, OSError) as exc:
            self._send_json({"error": str(exc)}, status=400)
        except Exception:  # pragma: no cover - rete o disco
            logger.exception("Errore non gestito nella dashboard")
            self._send_json(
                {"error": "Errore interno della dashboard. Controlla il terminale."},
                status=500,
            )

    def _api_get(self, path: str, query: dict[str, list[str]]) -> Any:
        service = self.server.service
        if path == "/api/health":
            return {"ok": True}
        if path == "/api/summary":
            return service.summary()
        if path == "/api/opportunities":
            return service.opportunities(
                _first(query, "market"),
                marketplace=_first(query, "marketplace"),
                min_margin=_first(query, "min_margin"),
                limit=_first(query, "limit"),
                offset=_first(query, "offset"),
            )
        if path == "/api/valuations":
            return service.valuations(
                _first(query, "market"),
                status=_first(query, "status"),
                limit=_first(query, "limit"),
                offset=_first(query, "offset"),
            )
        if path == "/api/business":
            return service.business(
                _first(query, "market"),
                channel=_first(query, "channel"),
            )
        if path == "/api/config":
            return service.configuration()
        if path == "/api/exports":
            return service.exports()
        if path == "/api/backups":
            return service.backups()
        if path == "/api/scan/status":
            return service.scan_status()
        if path == "/api/harvesters":
            return service.harvesters()
        if path == "/api/harvest/status":
            return service.harvest_status()
        if path == "/api/candidates":
            return service.candidate_files(_first(query, "market"))
        raise DashboardError("Endpoint non trovato", status=404)

    # ------------------------------------------------------------------ payload
    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise DashboardError("Content-Length non valido") from exc
        if length == 0:
            return {}
        # 20 MB: consente di inviare decine di migliaia di ISBN/EAN in un singolo scan.
        if length > 20_000_000:
            raise DashboardError("Corpo della richiesta troppo grande", status=413)
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise DashboardError("Corpo JSON non valido") from exc
        if not isinstance(data, dict):
            raise DashboardError("Il corpo JSON deve essere un oggetto")
        return data

    def _send_json(self, payload: Any, *, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_static(self, path: str) -> None:
        if path in ("/", "/index.html"):
            relative = Path("index.html")
        elif path.startswith("/static/"):
            relative = Path(path[len("/static/") :])
        else:
            raise DashboardError("Risorsa non trovata", status=404)
        if relative.is_absolute() or ".." in relative.parts:
            raise DashboardError("Risorsa non trovata", status=404)
        root = self.server.static_dir.resolve()
        target = (root / relative).resolve()
        if target != root and root not in target.parents:
            raise DashboardError("Risorsa non trovata", status=404)
        if not target.is_file():
            raise DashboardError("Risorsa non trovata", status=404)

        content = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in {
            "application/javascript",
            "application/json",
        }:
            content_type = f"{content_type}; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)


def _first(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    return values[0] if values else None


def create_server(
    config: Config,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    service: DashboardService | None = None,
    static_dir: str | Path | None = None,
) -> DashboardServer:
    if not 0 <= port <= 65535:
        raise ValueError("La porta deve essere compresa tra 0 e 65535")
    if not host.strip():
        raise ValueError("L'host non può essere vuoto")
    return DashboardServer(
        (host, port),
        service or DashboardService(config),
        Path(static_dir) if static_dir else STATIC_DIR,
    )


def serve(
    config: Config,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    service: DashboardService | None = None,
    open_browser: bool = False,
) -> int:
    server = create_server(config, host, port, service=service)
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}/"
    print(f"Dashboard pronta su {url}")
    print("Premi Ctrl+C per fermarla.")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, args=[url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard fermata.")
    finally:
        server.server_close()
    return 0


__all__ = ["DashboardHandler", "DashboardServer", "create_server", "serve"]
