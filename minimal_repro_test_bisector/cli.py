"""CLI for Minimal Repro Test Bisector."""
import argparse
import json
from typing import List, Optional
from .core import ReproBisectEngine, Verdict


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Minimize failing inputs with ddmin or bisect commit steps")
    parser.add_argument("--mode", choices=("ddmin", "bisect"), default="ddmin", help="Bisection algorithm")
    parser.add_argument("--file", help="Path to newline-delimited input items or steps")
    parser.add_argument("--require", action="append", default=[], help="Tokens required to trigger failure (ddmin)")
    parser.add_argument("--bad-index", type=int, default=7, help="First bad step index for bisect demo")
    parser.add_argument("--max-probes", type=int, default=None, help="Optional maximum oracle probe budget")
    args = parser.parse_args(argv)

    engine = ReproBisectEngine()
    if args.file:
        with open(args.file, "r", encoding="utf-8") as fh:
            items = [line.rstrip("\r\n") for line in fh if line.rstrip("\r\n")]
    else:
        items = [f"line_{i}" for i in range(16)]
        if args.mode == "ddmin":
            items[3] = "SET_ENV=broken"
            items[11] = "CALL_HANDLER()"

    if args.mode == "ddmin":
        required = args.require if args.require else ["SET_ENV=broken", "CALL_HANDLER()"]
        result = engine.ddmin(
            items,
            lambda sub: Verdict.FAIL if all(req in sub for req in required) else Verdict.PASS,
            max_probes=args.max_probes,
        )
    else:
        bad_idx = min(args.bad_index, len(items) - 1)
        result = engine.bisect_steps(
            items,
            lambda _step, idx: Verdict.FAIL if idx >= bad_idx else Verdict.PASS,
            max_probes=args.max_probes,
        )

    print(json.dumps(result.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
