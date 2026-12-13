"""Read where a stored batch thread stands, for entry points that poll it.

Read-only: nothing here runs a node, writes a checkpoint or computes a score,
rank or selection. The report is the same BatchReport projection as
``report_batch``; ``pending`` names the graph steps still to run, so an empty
tuple means the run reached its end and a non-empty one means it stopped part
way (resume it with ``resume_batch``).
"""

from dataclasses import dataclass

from langgraph.graph.state import CompiledStateGraph

from job_matching.application.use_cases.batch import batch_thread_id
from job_matching.application.use_cases.batch_report import (
    BatchReport,
    build_batch_report,
)
from job_matching.application.use_cases.policies import PolicyBundle

# A thread no batch can use (batch threads start with "batch:"); reading it
# only proves the checkpointer answers.
_PROBE = {"configurable": {"thread_id": "probe:checkpointer"}}


@dataclass(frozen=True)
class BatchSnapshot:
    report: BatchReport
    pending: tuple[str, ...]  # graph steps still to run; () when finished
    same_policies: bool  # False: resume_batch would refuse (new policy versions)


async def inspect_batch(
    graph: CompiledStateGraph, bundle: PolicyBundle, batch_id: str, *, synthetic: bool
) -> BatchSnapshot | None:
    """The stored state of a batch thread, or None if it has no checkpoint."""
    thread_id = batch_thread_id(bundle.posting.id, batch_id)
    snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    if not snapshot.values:
        return None
    return BatchSnapshot(
        report=build_batch_report(snapshot.values, synthetic=synthetic),
        pending=tuple(snapshot.next),
        same_policies=snapshot.values.get("policy_versions") == bundle.versions,
    )


async def check_checkpointer(graph: CompiledStateGraph) -> None:
    """Read an unused thread; raises whatever the checkpointer raises."""
    await graph.aget_state(_PROBE)
