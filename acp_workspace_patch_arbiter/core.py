"""Core ACP workspace patch arbiter with interval conflict resolution and LSP diagnostic gating."""
from collections import Counter
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Dict, List, Optional, Sequence, Tuple


class DiagnosticSeverity(IntEnum):
    """LSP DiagnosticSeverity constants."""

    ERROR = 1
    WARNING = 2
    INFO = 3
    HINT = 4


class ArbiterVerdict(str, Enum):
    """Disposition of an ACP workspace PatchProposal."""

    ACCEPTED = "accepted"
    CONFLICT_REJECTED = "conflict_rejected"
    DIAGNOSTIC_REJECTED = "diagnostic_rejected"
    STALE_REVISION = "stale_revision"
    INVALID_HUNK = "invalid_hunk"


class WorkspaceFileError(ValueError):
    """Raised on missing workspace files or invalid state operations."""


@dataclass(frozen=True)
class LspDiagnostic:
    """Normalized LSP diagnostic entry."""

    file_path: str
    line: int
    severity: DiagnosticSeverity
    code: str
    message: str


@dataclass(frozen=True)
class LineHunk:
    """1-based inclusive line replacement [start_line, end_line]; end_line == start_line - 1 denotes insertion."""

    start_line: int
    end_line: int
    replacement_lines: Tuple[str, ...]

    @property
    def is_insertion(self) -> bool:
        return self.end_line == self.start_line - 1


@dataclass(frozen=True)
class PatchProposal:
    """Proposed ACP file edit from an agent with post-edit LSP diagnostics."""

    proposal_id: str
    agent_id: str
    file_path: str
    base_revision: int
    hunks: Tuple[LineHunk, ...]
    post_diagnostics: Tuple[LspDiagnostic, ...] = ()
    priority: int = 0


@dataclass(frozen=True)
class PatchOutcome:
    """Arbitration decision for a single PatchProposal."""

    proposal_id: str
    agent_id: str
    file_path: str
    verdict: ArbiterVerdict
    reason: str
    conflicting_with: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ArbitrationReport:
    """Batch arbitration summary across one or more workspace files."""

    outcomes: Tuple[PatchOutcome, ...]
    accepted_ids: Tuple[str, ...]
    updated_files: Dict[str, Tuple[str, ...]]


def hunks_overlap(a: LineHunk, b: LineHunk) -> bool:
    """Determine if two 1-based line hunks overlap or insert at the exact same anchor."""
    if a.is_insertion and b.is_insertion:
        return a.start_line == b.start_line
    if a.is_insertion:
        return b.start_line <= a.start_line <= b.end_line + 1
    if b.is_insertion:
        return a.start_line <= b.start_line <= a.end_line + 1
    return not (a.end_line < b.start_line or b.end_line < a.start_line)


@dataclass
class _WorkspaceBuffer:
    lines: List[str]
    revision: int
    baseline_diagnostics: Tuple[LspDiagnostic, ...]


class AcpPatchArbiter:
    """Arbitrates concurrent ACP workspace edits with conflict and LSP error diagnostic gates."""

    def __init__(self) -> None:
        self._files: Dict[str, _WorkspaceBuffer] = {}

    def load_file(
        self,
        file_path: str,
        lines: Sequence[str],
        revision: int = 1,
        baseline_diagnostics: Sequence[LspDiagnostic] = (),
    ) -> None:
        """Load or reset a workspace file buffer and its baseline LSP diagnostics."""
        if revision < 1:
            raise WorkspaceFileError("revision must be >= 1.")
        self._files[file_path] = _WorkspaceBuffer(
            lines=list(lines),
            revision=revision,
            baseline_diagnostics=tuple(baseline_diagnostics),
        )

    def get_lines(self, file_path: str) -> Tuple[str, ...]:
        if file_path not in self._files:
            raise WorkspaceFileError(f"Unknown workspace file '{file_path}'.")
        return tuple(self._files[file_path].lines)

    def get_revision(self, file_path: str) -> int:
        if file_path not in self._files:
            raise WorkspaceFileError(f"Unknown workspace file '{file_path}'.")
        return self._files[file_path].revision

    @staticmethod
    def _validate_hunks(hunks: Sequence[LineHunk], total_lines: int) -> Optional[str]:
        if not hunks:
            return "Proposal contains no hunks."
        for idx, h in enumerate(hunks):
            if h.start_line < 1 or h.start_line > total_lines + 1:
                return f"Hunk start_line {h.start_line} out of bounds [1, {total_lines + 1}]."
            if h.end_line < h.start_line - 1 or h.end_line > total_lines:
                return f"Hunk end_line {h.end_line} out of bounds for start_line {h.start_line}."
            for other in hunks[idx + 1 :]:
                if hunks_overlap(h, other):
                    return "Proposal contains internally overlapping hunks."
        return None

    @staticmethod
    def _new_error_diagnostics(
        baseline: Sequence[LspDiagnostic],
        post: Sequence[LspDiagnostic],
    ) -> List[LspDiagnostic]:
        base_errors = Counter(
            (d.code, d.message) for d in baseline if d.severity == DiagnosticSeverity.ERROR
        )
        new_errors: List[LspDiagnostic] = []
        for diag in post:
            if diag.severity != DiagnosticSeverity.ERROR:
                continue
            sig = (diag.code, diag.message)
            if base_errors[sig] > 0:
                base_errors[sig] -= 1
            else:
                new_errors.append(diag)
        return new_errors

    @staticmethod
    def _apply_hunks(lines: List[str], hunks: Sequence[LineHunk]) -> List[str]:
        working = list(lines)
        for hunk in sorted(hunks, key=lambda h: (h.start_line, h.end_line), reverse=True):
            start_idx = hunk.start_line - 1
            end_idx = hunk.end_line  # inclusive 1-based maps to exclusive slice end
            working[start_idx:end_idx] = list(hunk.replacement_lines)
        return working

    def arbitrate_and_apply(self, proposals: Sequence[PatchProposal]) -> ArbitrationReport:
        """Arbitrate a batch of concurrent proposals, applying non-conflicting safe edits."""
        ordered = sorted(
            enumerate(proposals),
            key=lambda pair: (-pair[1].priority, pair[0]),
        )
        outcomes_by_idx: Dict[int, PatchOutcome] = {}
        accepted_per_file: Dict[str, List[PatchProposal]] = {}

        for orig_idx, prop in ordered:
            buf = self._files.get(prop.file_path)
            if buf is None:
                outcomes_by_idx[orig_idx] = PatchOutcome(
                    prop.proposal_id,
                    prop.agent_id,
                    prop.file_path,
                    ArbiterVerdict.INVALID_HUNK,
                    f"File '{prop.file_path}' is not loaded in workspace.",
                )
                continue
            if prop.base_revision != buf.revision:
                outcomes_by_idx[orig_idx] = PatchOutcome(
                    prop.proposal_id,
                    prop.agent_id,
                    prop.file_path,
                    ArbiterVerdict.STALE_REVISION,
                    f"Base revision {prop.base_revision} != current revision {buf.revision}.",
                )
                continue

            hunk_err = self._validate_hunks(prop.hunks, len(buf.lines))
            if hunk_err is not None:
                outcomes_by_idx[orig_idx] = PatchOutcome(
                    prop.proposal_id,
                    prop.agent_id,
                    prop.file_path,
                    ArbiterVerdict.INVALID_HUNK,
                    hunk_err,
                )
                continue

            new_errors = self._new_error_diagnostics(buf.baseline_diagnostics, prop.post_diagnostics)
            if new_errors:
                outcomes_by_idx[orig_idx] = PatchOutcome(
                    prop.proposal_id,
                    prop.agent_id,
                    prop.file_path,
                    ArbiterVerdict.DIAGNOSTIC_REJECTED,
                    f"Blocked {len(new_errors)} new LSP error(s): {new_errors[0].code} ({new_errors[0].message}).",
                )
                continue

            conflicts: List[str] = []
            for winner in accepted_per_file.get(prop.file_path, []):
                if any(hunks_overlap(ha, hb) for ha in prop.hunks for hb in winner.hunks):
                    conflicts.append(winner.proposal_id)

            if conflicts:
                outcomes_by_idx[orig_idx] = PatchOutcome(
                    prop.proposal_id,
                    prop.agent_id,
                    prop.file_path,
                    ArbiterVerdict.CONFLICT_REJECTED,
                    f"Overlaps line ranges of higher-priority proposal(s): {', '.join(conflicts)}.",
                    conflicting_with=tuple(conflicts),
                )
                continue

            accepted_per_file.setdefault(prop.file_path, []).append(prop)
            outcomes_by_idx[orig_idx] = PatchOutcome(
                prop.proposal_id,
                prop.agent_id,
                prop.file_path,
                ArbiterVerdict.ACCEPTED,
                "Accepted with zero hunk conflicts and zero new LSP errors.",
            )

        updated_files: Dict[str, Tuple[str, ...]] = {}
        for file_path, winners in accepted_per_file.items():
            buf = self._files[file_path]
            combined_hunks = [h for p in winners for h in p.hunks]
            buf.lines = self._apply_hunks(buf.lines, combined_hunks)
            buf.revision += 1
            updated_files[file_path] = tuple(buf.lines)

        ordered_outcomes = tuple(outcomes_by_idx[i] for i in range(len(proposals)))
        accepted_ids = tuple(
            o.proposal_id for o in ordered_outcomes if o.verdict == ArbiterVerdict.ACCEPTED
        )
        return ArbitrationReport(
            outcomes=ordered_outcomes,
            accepted_ids=accepted_ids,
            updated_files=updated_files,
        )
