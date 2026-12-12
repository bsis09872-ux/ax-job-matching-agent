import pytest
from pydantic import ValidationError

from job_matching.application.deep_agent import (
    CandidateEvidence,
    EvidenceFindings,
    EvidenceRequest,
    ExplorationBudget,
    ExplorationStatus,
    ExplorationUsage,
    usable_evidence,
)
from job_matching.infrastructure.deep_agents.null_explorer import NullEvidenceExplorer

BUDGET = ExplorationBudget(
    max_steps=3, timeout_seconds=10, max_tokens=1000, allowed_tools=frozenset()
)


def request(**overrides):
    values = dict(
        application_id="a1",
        criterion_id="X1",
        issue="conflicting statements",
        allowed_documents=frozenset({"doc-resume"}),
        budget=BUDGET,
    )
    values.update(overrides)
    return EvidenceRequest(**values)


def evidence(document_ref="doc-resume"):
    return CandidateEvidence(document_ref=document_ref, quote="text", claim="fact")


def test_found_requires_evidence_and_others_forbid_it():
    with pytest.raises(ValidationError):
        EvidenceFindings(status=ExplorationStatus.FOUND)
    with pytest.raises(ValidationError):
        EvidenceFindings(status=ExplorationStatus.NOT_FOUND, evidence=(evidence(),))


def test_contracts_reject_scoring_fields():
    with pytest.raises(ValidationError):
        EvidenceFindings(status=ExplorationStatus.NOT_FOUND, grade=4)
    with pytest.raises(ValidationError):
        CandidateEvidence(document_ref="d", quote="q", claim="c", score=100)


def test_request_requires_allowed_documents():
    with pytest.raises(ValidationError):
        request(allowed_documents=frozenset())


@pytest.mark.parametrize(
    "status",
    [
        ExplorationStatus.NOT_FOUND,
        ExplorationStatus.BUDGET_EXHAUSTED,
        ExplorationStatus.FAILED,
        ExplorationStatus.DISABLED,
    ],
)
def test_nothing_usable_unless_found(status):
    assert usable_evidence(request(), EvidenceFindings(status=status)) == ()


def test_evidence_outside_allowed_documents_is_dropped():
    findings = EvidenceFindings(
        status=ExplorationStatus.FOUND,
        evidence=(evidence(), evidence("doc-other")),
    )
    assert usable_evidence(request(), findings) == (evidence(),)


@pytest.mark.parametrize(
    "usage",
    [
        ExplorationUsage(steps=4),
        ExplorationUsage(tokens=1001),
        ExplorationUsage(elapsed_seconds=10.5),
    ],
)
def test_over_budget_findings_are_not_trusted(usage):
    findings = EvidenceFindings(
        status=ExplorationStatus.FOUND, evidence=(evidence(),), usage=usage
    )
    assert usable_evidence(request(), findings) == ()


@pytest.mark.asyncio
async def test_null_explorer_reports_disabled():
    findings = await NullEvidenceExplorer().explore(request())
    assert findings.status is ExplorationStatus.DISABLED
    assert findings.evidence == ()
