"""Command-line access to the verifier and deterministic QA engine."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _source(path: str) -> str:
    return sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")


def _lint(path: str) -> int:
    from formir.linter.engine import lint

    diagnostics = lint(_source(path))
    print(json.dumps([item.model_dump(mode="json") for item in diagnostics], ensure_ascii=True, indent=2))
    return int(any(item.severity == "error" for item in diagnostics))


def lint_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="formir-lint")
    parser.add_argument("source", help="FormIR file path or - for stdin")
    return _lint(parser.parse_args(argv).source)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="formir")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("lint", "format", "simulate"):
        command = commands.add_parser(name)
        command.add_argument("source", help="FormIR file path or - for stdin")
        if name == "simulate":
            command.add_argument("--seed", type=int, default=42)
            command.add_argument("--n", type=int, default=1000)
    promote = commands.add_parser("promote-failure", help="Save a failed trace as a regression")
    promote.add_argument("trace_id")
    args = parser.parse_args(argv)
    if args.command == "promote-failure":
        from formir.evals.promote_failure import promote_failure
        from formir.paths import state_root

        try:
            result = promote_failure(args.trace_id, root=state_root())
        except FileNotFoundError:
            print("No persisted trace artifact exists for this identifier", file=sys.stderr)
            return 1
        except ValueError as error:
            print(str(error), file=sys.stderr)
            return 1
        print(result.model_dump_json(indent=2))
        return 0
    if args.command == "lint":
        return _lint(args.source)
    if args.command == "format":
        from formir.dsl.parser import ParseError, parse
        from formir.dsl.serializer import serialize

        try:
            print(serialize(parse(_source(args.source))), end="")
        except ParseError as error:
            print(str(error), file=sys.stderr)
            return 1
        return 0
    from formir.vm.models import SimulationConfig
    from formir.vm.runtime import InvalidProgram, simulate

    if args.n < 1:
        parser.error("--n must be positive")
    try:
        result = simulate(_source(args.source), SimulationConfig(n=args.n, seed=args.seed))
    except InvalidProgram as error:
        print(json.dumps([item.model_dump(mode="json") for item in error.diagnostics]), file=sys.stderr)
        return 1
    print(result.model_dump_json(exclude={"records"}, indent=2))
    return int(not result.conservation.ok)


if __name__ == "__main__":
    raise SystemExit(main())
