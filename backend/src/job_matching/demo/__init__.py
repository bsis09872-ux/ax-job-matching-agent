"""Local demo batch: the real graph, use cases, checkpointer and publishing rules,
with synthetic applicants and stand-ins for the collaborators that do not exist yet.

LOCAL DEMO ONLY — a composition root like drive_auth. No layer and not wiring
may import it (backend/tests/test_architecture.py). Its output is marked
``synthetic: true`` and is not an evaluation.

Replacing a stand-in with a real adapter is one field of GraphDeps:

    deps = demo_deps(files, salary=wiring.build_salary_reference(SalaryMCPSettings()))

| GraphDeps field | demo stand-in            | real adapter (status)                                   |
|-----------------|--------------------------|---------------------------------------------------------|
| documents       | DemoDocuments            | infrastructure/drive/source.DriveDocumentSource (built) |
| parser          | DemoParser               | KorDoc adapter (separate PR)                            |
| masker          | DemoMasker               | — (planned)                                             |
| extractor       | DemoExtractor            | — (planned, LLM)                                        |
| evaluators      | DemoEvaluator x2         | application/graph/judges.Judge (built, needs a model)   |
| reviewer        | DemoReviewer             | in progress (separate PR)                               |
| salary          | DemoSalary               | infrastructure/salary_mcp/client.SalaryMCPClient (built)|
| questions       | DemoQuestions            | in progress (separate PR)                               |
| publisher       | CardPublishingService over InMemoryCardGateway | ... over NotionMCPCardGateway (built, writes need approval) |
"""

import dataclasses
from typing import Any

from job_matching.application.cards.publishing import CardPublishingService
from job_matching.application.graph.runtime import GraphDeps, GraphSettings, Retry
from job_matching.demo.collaborators import (
    DemoDocuments,
    DemoEvaluator,
    DemoExtractor,
    DemoMasker,
    DemoParser,
    DemoQuestions,
    DemoReviewer,
    DemoSalary,
    InMemoryCardGateway,
)

# Operational values for the demo only; the real values are still to be agreed
# (architecture guide §7), so they are not defaults anywhere else.
DEMO_SETTINGS = GraphSettings(
    io_retry=Retry(attempts=2),
    llm_retry=Retry(attempts=2),
    output_fix_attempts=1,
    model_name="demo-synthetic",
)


async def _no_sleep(_seconds: float) -> None:
    return None


def demo_deps(files: dict[str, bytes], **real: Any) -> GraphDeps:
    """GraphDeps made of stand-ins; pass real adapters by field name to replace them."""
    deps = GraphDeps(
        documents=DemoDocuments(files),
        parser=DemoParser(),
        masker=DemoMasker(),
        extractor=DemoExtractor(),
        evaluators={
            "Tech Lead": DemoEvaluator("Tech Lead"),
            "HR Agent": DemoEvaluator("HR Agent"),
        },
        reviewer=DemoReviewer(),
        salary=DemoSalary(),
        questions=DemoQuestions(),
        publisher=CardPublishingService(InMemoryCardGateway()),
        sleep=_no_sleep,
    )
    return dataclasses.replace(deps, **real) if real else deps
