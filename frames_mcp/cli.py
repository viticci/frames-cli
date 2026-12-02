"""`frames mcp ...` and `frames host ...`, called from the `frames` script."""

from __future__ import annotations

import argparse
from pathlib import Path

from . import launcher
from .hostctl import dispatch as host_dispatch
from .hostctl import register_host_command
from .mcp_cli import dispatch as mcp_dispatch
from .mcp_cli import register_mcp_command


def main(argv: list[str], *, engine_path: Path) -> int:
    launcher.set_engine(engine_path)
    parser = argparse.ArgumentParser(prog="frames")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_mcp_command(sub)
    register_host_command(sub, engine_path)
    args = parser.parse_args(argv)
    if args.cmd == "mcp":
        return mcp_dispatch(args)
    return host_dispatch(args)
