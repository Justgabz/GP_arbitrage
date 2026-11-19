"""Comando ``arbitrage dashboard``: interfaccia locale nel browser."""

from __future__ import annotations

import argparse

from arbitrage.cli.common import project_config
from arbitrage.core.config import config_path
from arbitrage.dashboard.server import serve
from arbitrage.dashboard.service import DashboardService


def register(subparsers: argparse._SubParsersAction) -> None:
    dashboard = subparsers.add_parser(
        "dashboard", help="Avvia la dashboard locale nel browser"
    )
    dashboard.add_argument(
        "--host",
        default="127.0.0.1",
        help="Indirizzo di ascolto (default: 127.0.0.1, solo locale)",
    )
    dashboard.add_argument(
        "--port", type=int, default=8765, help="Porta HTTP (default: 8765)"
    )
    dashboard.add_argument(
        "--open",
        action="store_true",
        help="Apre il browser all'avvio",
    )
    dashboard.set_defaults(handler=_dashboard)


def _dashboard(args: argparse.Namespace) -> int:
    if not 0 <= args.port <= 65535:
        raise ValueError("La porta deve essere compresa tra 0 e 65535")
    config = project_config(args.config)
    service = DashboardService(config, config_source=config_path(args.config))
    return serve(
        config,
        host=args.host,
        port=args.port,
        service=service,
        open_browser=args.open,
    )
