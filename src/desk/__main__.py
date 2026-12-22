"""Commands: `python -m desk demo`, `worker`, `send FILE...`, `add-user NAME ROLE`, `numbers` and `check`."""

import argparse
import json
import logging
import sys
from pathlib import Path

from desk.extract.reader import InvoiceReader
from desk.settings import make_desk, make_store
from desk.workflow.access import ROLES, add_user
from desk.workflow.metrics import alerts, numbers, prices_from_env
from desk.workflow.worker import Worker


def main() -> None:
    parser = argparse.ArgumentParser(prog="desk", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("worker", help="read, decide and post until stopped")
    demo = commands.add_parser("demo", help="the desk for visitors, on made-up invoices")
    demo.add_argument("--host", default="127.0.0.1")
    demo.add_argument("--port", type=int, default=8000)
    demo.add_argument("--build", action="store_true", help="only prepare the invoices, again if need be")
    send = commands.add_parser("send", help="open a case for each PDF")
    send.add_argument("files", type=Path, nargs="+")
    user = commands.add_parser("add-user", help="create a person, or replace their role and token")
    user.add_argument("name")
    user.add_argument("role", choices=ROLES)
    count = commands.add_parser("numbers", help="what was approved, stopped, corrected and spent")
    count.add_argument("--days", type=float, default=30)
    commands.add_parser(
        "check", help="print alerts, and end with 1 if there are any; run it from a scheduler"
    )
    args = parser.parse_args()
    if args.command == "numbers":
        print(json.dumps(numbers(make_store(), args.days, prices_from_env()), indent=1))
        return
    if args.command == "check":
        found = alerts(make_store())
        print("\n".join(found) or "nothing to report")
        sys.exit(bool(found))
    if args.command == "add-user":
        print("Token, shown only once:", add_user(make_store(), args.name, args.role))
        return
    if args.command == "demo":
        from desk.demo import build, run

        return build(Path("data/demo")) if args.build else run(args.host, args.port)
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
