"""Run, audit and evaluate the deterministic integration fixture."""
import argparse
import json
from pathlib import Path

from .wire import read_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    execute = commands.add_parser("run", help="run the online fixture and seal its artifacts")
    execute.add_argument("--config", type=Path, required=True)
    execute.add_argument("--out", type=Path, required=True)
    execute.add_argument("--library", type=Path)
    verify = commands.add_parser("audit", help="verify the sealed run and all publications")
    verify.add_argument("--run", type=Path, required=True)
    for name, help_text in (("diagnose", "report attempt evidence with offline labels"),
                            ("summary", "score every offered demand with offline labels")):
        evaluate = commands.add_parser(name, help=help_text)
        evaluate.add_argument("--run", type=Path, required=True)
        evaluate.add_argument("--annotations", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "run":
            from .run import run

            manifest = run(read_json(args.config.read_bytes()), args.out, args.library)
            result = dict(path=str(args.out), status=manifest["status"], kind=manifest["kind"], schema=manifest["schema"])
        elif args.command == "audit":
            from .audit import audit

            result = audit(args.run)
        else:
            from .diagnose import diagnose, summary

            evaluate = diagnose if args.command == "diagnose" else summary
            result = evaluate(args.run, read_json(args.annotations.read_bytes()))
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError, LookupError) as exc:
        parser.exit(1, f"{args.command} failed: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
