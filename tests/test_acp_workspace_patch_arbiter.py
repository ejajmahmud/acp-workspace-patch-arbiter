"""Unit tests for acp_workspace_patch_arbiter."""
import io
import json
import unittest
from contextlib import redirect_stdout

from acp_workspace_patch_arbiter import (
    AcpPatchArbiter,
    ArbiterVerdict,
    DiagnosticSeverity,
    LineHunk,
    LspDiagnostic,
    PatchProposal,
    hunks_overlap,
)
from acp_workspace_patch_arbiter.cli import main


class TestAcpWorkspacePatchArbiter(unittest.TestCase):
    def setUp(self) -> None:
        self.arbiter = AcpPatchArbiter()
        self.arbiter.load_file(
            "service.py",
            ["line1", "line2", "line3", "line4"],
            revision=1,
            baseline_diagnostics=(
                LspDiagnostic("service.py", 4, DiagnosticSeverity.ERROR, "W999", "Existing error"),
            ),
        )

    def test_non_overlapping_multi_agent_merge_and_revision_bump(self) -> None:
        p1 = PatchProposal("p1", "a1", "service.py", 1, (LineHunk(1, 1, ("LINE_1",)),), priority=10)
        p2 = PatchProposal("p2", "a2", "service.py", 1, (LineHunk(3, 4, ("LINE_3", "LINE_4A", "LINE_4B")),), priority=5)
        report = self.arbiter.arbitrate_and_apply([p1, p2])
        self.assertEqual(report.accepted_ids, ("p1", "p2"))
        self.assertEqual(self.arbiter.get_revision("service.py"), 2)
        self.assertEqual(
            self.arbiter.get_lines("service.py"),
            ("LINE_1", "line2", "LINE_3", "LINE_4A", "LINE_4B"),
        )

    def test_overlapping_hunks_resolved_by_priority(self) -> None:
        low = PatchProposal("low", "a1", "service.py", 1, (LineHunk(2, 3, ("x",)),), priority=1)
        high = PatchProposal("high", "a2", "service.py", 1, (LineHunk(1, 2, ("y",)),), priority=9)
        report = self.arbiter.arbitrate_and_apply([low, high])
        outcomes = {o.proposal_id: o for o in report.outcomes}
        self.assertEqual(outcomes["high"].verdict, ArbiterVerdict.ACCEPTED)
        self.assertEqual(outcomes["low"].verdict, ArbiterVerdict.CONFLICT_REJECTED)
        self.assertEqual(outcomes["low"].conflicting_with, ("high",))

    def test_zero_width_insertion_overlap_detection(self) -> None:
        ins1 = LineHunk(2, 1, ("# insert before 2",))
        ins2 = LineHunk(2, 1, ("# competing insert",))
        self.assertTrue(hunks_overlap(ins1, ins2))
        ins_far = LineHunk(4, 3, ("# insert before 4",))
        self.assertFalse(hunks_overlap(ins1, ins_far))

    def test_lsp_diagnostic_gate_blocks_new_error_but_allows_baseline(self) -> None:
        ok_prop = PatchProposal(
            "ok",
            "a1",
            "service.py",
            1,
            (LineHunk(1, 1, ("ok1",)),),
            post_diagnostics=(
                LspDiagnostic("service.py", 4, DiagnosticSeverity.ERROR, "W999", "Existing error"),
                LspDiagnostic("service.py", 1, DiagnosticSeverity.WARNING, "W100", "Unused var"),
            ),
        )
        bad_prop = PatchProposal(
            "bad",
            "a2",
            "service.py",
            1,
            (LineHunk(2, 2, ("bad2",)),),
            post_diagnostics=(
                LspDiagnostic("service.py", 4, DiagnosticSeverity.ERROR, "W999", "Existing error"),
                LspDiagnostic("service.py", 2, DiagnosticSeverity.ERROR, "E101", "SyntaxError"),
            ),
        )
        report = self.arbiter.arbitrate_and_apply([ok_prop, bad_prop])
        outcomes = {o.proposal_id: o for o in report.outcomes}
        self.assertEqual(outcomes["ok"].verdict, ArbiterVerdict.ACCEPTED)
        self.assertEqual(outcomes["bad"].verdict, ArbiterVerdict.DIAGNOSTIC_REJECTED)

    def test_stale_revision_and_out_of_bounds_hunk_rejected(self) -> None:
        stale = PatchProposal("st", "a1", "service.py", 0, (LineHunk(1, 1, ("x",)),))
        oob = PatchProposal("oob", "a2", "service.py", 1, (LineHunk(99, 99, ("x",)),))
        report = self.arbiter.arbitrate_and_apply([stale, oob])
        outcomes = {o.proposal_id: o for o in report.outcomes}
        self.assertEqual(outcomes["st"].verdict, ArbiterVerdict.STALE_REVISION)
        self.assertEqual(outcomes["oob"].verdict, ArbiterVerdict.INVALID_HUNK)

    def test_cli_demo_and_fail_diagnostic_flag(self) -> None:
        out_ok = io.StringIO()
        with redirect_stdout(out_ok):
            rc = main(["--demo"])
        self.assertEqual(rc, 0)
        data = json.loads(out_ok.getvalue())
        self.assertEqual(data["accepted_ids"], ["p1", "p3"])

        out_fail = io.StringIO()
        with redirect_stdout(out_fail):
            rc_fail = main(["--fail-diagnostic"])
        self.assertEqual(rc_fail, 1)
