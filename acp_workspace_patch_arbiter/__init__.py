"""ACP Workspace Patch Arbiter: line-range conflict detection and LSP diagnostic gate."""
from .core import (
    AcpPatchArbiter,
    ArbitrationReport,
    ArbiterVerdict,
    DiagnosticSeverity,
    LineHunk,
    LspDiagnostic,
    PatchOutcome,
    PatchProposal,
    WorkspaceFileError,
    hunks_overlap,
)

__version__ = "0.1.0"
__all__ = [
    "AcpPatchArbiter",
    "ArbitrationReport",
    "ArbiterVerdict",
    "DiagnosticSeverity",
    "LineHunk",
    "LspDiagnostic",
    "PatchOutcome",
    "PatchProposal",
    "WorkspaceFileError",
    "hunks_overlap",
]
