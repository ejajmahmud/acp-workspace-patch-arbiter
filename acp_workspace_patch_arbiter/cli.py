"""CLI entrypoint for acp-workspace-patch-arbiter."""
import argparse
import json
import sys
from typing import List, Optional

from .core import (
    AcpPatchArbiter,
    DiagnosticSeverity,
    LineHunk,
    LspDiagnostic,
    PatchProposal,
    WorkspaceFileError,
)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="acp-workspace-patch-arbiter",
        description="Arbitrate concurrent ACP workspace edits with conflict and LSP diagnostic gates.",
    )
    parser.add_argument(
        "--fail-diagnostic",
        action="store_true",
        help="Simulate a proposal introducing a new LSP error diagnostic",
    )
    parser.add_argument("--demo", action="store_true", help="Run ACP patch arbitration demo")
    args = parser.parse_args(argv)

    try:
        arbiter = AcpPatchArbiter()
        arbiter.load_file("main.py", ["def greet(name):", "    return f'hi {name}'", ""], revision=1)
        diags = (
            (LspDiagnostic("main.py", 2, DiagnosticSeverity.ERROR, "E001", "Undefined name 'oops'"),)
            if args.fail_diagnostic
            else ()
        )
        proposals = [
            PatchProposal(
                "p1", "agent-types", "main.py", 1,
                (LineHunk(1, 1, ("def greet(name: str) -> str:",)),),
                post_diagnostics=diags,
                priority=10,
            ),
            PatchProposal(
                "p2", "agent-overlap", "main.py", 1,
                (LineHunk(1, 2, ("def greet(user):", "    return user")),),
                priority=5,
            ),
            PatchProposal(
                "p3", "agent-docs", "main.py", 1,
                (LineHunk(3, 3, ("# Greet helper",)),),
                priority=7,
            ),
        ]
        report = arbiter.arbitrate_and_apply(proposals)
        print(
            json.dumps(
                {
                    "status": "ok",
                    "accepted_ids": list(report.accepted_ids),
                    "outcomes": [
                        {
                            "proposal_id": o.proposal_id,
                            "verdict": o.verdict.value,
                            "reason": o.reason,
                        }
                        for o in report.outcomes
                    ],
                    "new_revision": arbiter.get_revision("main.py"),
                    "merged_lines": list(arbiter.get_lines("main.py")),
                },
                indent=2,
            )
        )
        return 1 if args.fail_diagnostic and "p1" not in report.accepted_ids else 0
    except WorkspaceFileError as exc:
        print(json.dumps({"status": "error", "detail": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
