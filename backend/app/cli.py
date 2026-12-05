"""Local staff administration CLI.

Usage (from ``backend/``)::

    python -m app.cli bootstrap-super-admin --email owner@example.com

Only the bootstrap lives here. Granting and revoking the Admin role is an audited API
action that requires a Super Admin, so it is deliberately *not* exposed on the command
line where it would leave no actor behind.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from app.db.session import SessionLocal
from app.services import staff as service


def _bootstrap_super_admin(email: str) -> int:
    with SessionLocal() as db:
        try:
            change = service.bootstrap_super_admin(db, email=email)
        except Exception as exc:  # HTTPException from the service carries the message
            detail = getattr(exc, "detail", None) or str(exc)
            print(f"error: {detail}", file=sys.stderr)
            return 1

    if not change.changed:
        print(f"{email} is already a Super Admin; nothing to do.")
        return 0
    print(f"{email} is now a Super Admin (audit event recorded).")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="KRISHIMA staff administration (local only).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    bootstrap = sub.add_parser(
        "bootstrap-super-admin",
        help="Grant super_admin to an existing account (first one only).",
    )
    bootstrap.add_argument(
        "--email",
        required=True,
        help="Email of an already-registered account to promote.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "bootstrap-super-admin":
        return _bootstrap_super_admin(args.email)
    return 2  # pragma: no cover - argparse rejects unknown commands first


if __name__ == "__main__":
    raise SystemExit(main())
