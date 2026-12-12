"""Explorer used when Deep Agent exploration is disabled."""

from job_matching.application.deep_agent import (
    EvidenceFindings,
    EvidenceRequest,
    ExplorationStatus,
)


class NullEvidenceExplorer:
    """Returns DISABLED so the graph keeps Unknown or review-needed states."""

    async def explore(self, request: EvidenceRequest) -> EvidenceFindings:
        return EvidenceFindings(status=ExplorationStatus.DISABLED)
