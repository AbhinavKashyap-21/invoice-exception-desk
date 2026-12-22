"""Commands: `python -m desk demo`, `worker`, `send FILE...` and `add-user NAME ROLE`."""

import argparse
import logging
from pathlib import Path

from desk.extract.reader import InvoiceReader
from desk.settings import make_desk, make_store
from desk.workflow.access import ROLES, add_user
from desk.workflow.worker import Worker


def main() -> None:
    parser = argparse.ArgumentParser(prog="desk", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker", help="read, decide and post until stopped")
    demo = commands.add_parser("demo", help="try the whole desk on made-up invoices")
    demo.add_argument("--port", type=int, default=8000)
    send = commands.add_parser("send", help="open a case for each PDF")
    send.add_argument("files", type=Path, nargs="+")
    user = commands.add_parser("add-user", help="create a person, or replace their role and token")
    user.add_argument("name")
    user.add_argument("role", choices=ROLES)
    args = parser.parse_args()
    if args.command == "add-user":
        print("Token, shown only once:", add_user(make_store(), args.name, args.role))
        return
    if args.command == "demo":
        from desk.demo import run

        return run(args.port)
    if args.command == "send":
        desk = make_desk()
        for path in args.files:
            case_id, new = desk.ingest(path.read_bytes(), "command line")
            print(f"{path}: case {case_id}{'' if new else ', already known'}")
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    Worker(make_desk(), InvoiceReader()).run()


if __name__ == "__main__":
    main()
