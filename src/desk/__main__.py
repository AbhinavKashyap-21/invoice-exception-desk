"""Commands: `python -m desk worker` and `python -m desk add-user NAME ROLE`."""

import argparse
import logging

from desk.extract.reader import InvoiceReader
from desk.settings import make_desk, make_store
from desk.workflow.access import ROLES, add_user
from desk.workflow.worker import Worker


def main() -> None:
    parser = argparse.ArgumentParser(prog="desk", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker", help="read, decide and post until stopped")
    user = commands.add_parser("add-user", help="create a person, or replace their role and token")
    user.add_argument("name")
    user.add_argument("role", choices=ROLES)
    args = parser.parse_args()
    if args.command == "add-user":
        print("Token, shown only once:", add_user(make_store(), args.name, args.role))
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    Worker(make_desk(), InvoiceReader()).run()


if __name__ == "__main__":
    main()
