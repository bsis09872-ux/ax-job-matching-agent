"""Applicant subgraph: one application from documents to a stored EvaluationResult.

    intake ─▶ extract ─▶ salary ─▶ consensus ─▶ settle ─▶ finalize ─▶ END
       │         │                    ▲            │
       └─────────┴──(system issue)────┼────────────┼──▶ finalize
                                      │            ▼
                                      └──────── supplement   (Unknown ∧ portfolio ∧ limit)
                                                   └─(failed)──▶ finalize

Rules carried from the design:
- intake fetches, parses and masks in one node, so the raw file and unmasked
  text never reach State or a checkpoint.
- System causes become SystemIssue (stage 파싱 / 근거 장부 / 평가 출력 / 정책) and
  the result leaves ranking; they are never turned into Unknown or zero.
- The salary reference degrades gracefully: a failure is recorded in
  ``salary_status`` (domain) with retry information in ``salary_retry``, and
  evaluation, scoring, ranking and selection go on. It is never a SystemIssue.
- A portfolio supplement runs only for Unknown criteria, only if a portfolio was
  submitted, at most EvaluationPolicy.max_supplements times. It re-enters
  consensus for the Unknown criteria only and the round count continues.
"""

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError

from job_matching.application.contracts import ExtractionRequest
from job_matching.application.graph.consensus import build_consensus_graph
from job_matching.application.graph.runtime import (
    GraphDeps,
    GraphSettings,
    RetryExhausted,
    call,
    safe_errors,
)
from job_matching.application.graph.state import ApplicantGraphState
from job_matching.application.models.salary import SalaryRetry
from job_matching.domain.eval_weights import finalize as score_and_store
from job_matching.domain.state import (
    DocKind,
    Document,
    Ledger,
    SupplementRecord,
    SystemIssue,
    add_facts,
)

# Keys the consensus subgraph may change; reducer keys are handed back as deltas.
_CONSENSUS_KEYS = ("tech_lead", "hr_agent", "consensus_round", "criteria")


def unknown_criteria(state: ApplicantGraphState) -> list[str]:
    return sorted(
        c for c, r in state.get("criteria", {}).items() if r.status == "unknown"
    )


def build_applicant_graph(
    deps: GraphDeps, settings: GraphSettings
) -> CompiledStateGraph:
    consensus_graph = build_consensus_graph(deps, settings)

    async def masked_document(ref: str, kind: DocKind, name: str) -> Document:
        """Fetch → parse → mask. Raw bytes and unmasked text stay local."""
        data, _ = await call(settings.io_retry, deps.sleep, deps.documents.fetch, ref)
        text, _ = await call(
            settings.io_retry, deps.sleep, deps.parser.parse, data, kind=kind
        )
        masked, _ = await call(
            settings.io_retry,
            deps.sleep,
            deps.masker.mask,
            text,
            kind=kind,
            applicant_name=name,
        )
        return Document(kind=kind, text=masked, masked=True)

    async def extract_into(
        state: ApplicantGraphState, ledger: Ledger, document: Document
    ):
        """Extract facts from ``document`` and add them to ``ledger``.

        A ledger check failure (quote not in the source, clashing IDs) is fed
        back and re-requested up to output_fix_attempts times.
        Returns (new ledger, extraction) or raises LedgerRejected.
        """
        feedback: list[str] = []
        known = [f.id for f in ledger.facts]
        for _ in range(settings.output_fix_attempts + 1):
            request = ExtractionRequest(
                application_id=state["application"].id,
                document=document,
                posting=state["posting"],
                known_fact_ids=known,
                feedback=feedback,
            )
            extraction, _ = await call(
                settings.llm_retry, deps.sleep, deps.extractor.extract, request
            )
            try:
                if document.kind == "이력서":
                    new = Ledger(
                        documents=ledger.documents,
                        facts=extraction.facts,
                        min_text_chars=ledger.min_text_chars,
                    )
                else:
                    new = add_facts(ledger, document, extraction.facts)
                return new, extraction
            except ValidationError as e:
                feedback = safe_errors(e)
            except ValueError as e:  # add_facts: clashing fact IDs
                feedback = [str(e)]
        raise LedgerRejected(len(feedback))

    async def intake(state: ApplicantGraphState) -> dict:
        app, policy = state["application"], state["policy"]
        base = {
            "supplement": SupplementRecord(submitted=app.portfolio_submitted),
            "consensus_round": 1,
            "model_name": settings.model_name,
            "prompt_versions": {},
            "salary_status": "pending",
        }
        try:
            resume = await masked_document(app.resume_ref, "이력서", app.name)
        except RetryExhausted as e:
            return base | _issue("파싱", f"이력서 수집·파싱 실패 ({e.error_type})", e)
        try:
            ledger = Ledger(
                documents=[resume], facts=[], min_text_chars=policy.min_text_chars
            )
        except ValidationError as e:
            return base | {
                "system_issues": [SystemIssue(stage="파싱", detail=safe_errors(e)[0])]
            }
        return base | {"ledger": ledger}

    async def extract(state: ApplicantGraphState) -> dict:
        ledger = state["ledger"]
        try:
            new, extraction = await extract_into(state, ledger, ledger.documents[0])
        except RetryExhausted as e:
            return _issue("근거 장부", f"근거 추출 호출 실패 ({e.error_type})", e)
        except LedgerRejected:
            return {
                "system_issues": [
                    SystemIssue(
                        stage="근거 장부",
                        detail="근거 장부 검증 실패",
                        retries=settings.output_fix_attempts,
                    )
                ]
            }
        return {
            "ledger": new,
            "years_of_exp": extraction.years_of_exp,
            "desired_pay": extraction.desired_pay,
        }

    async def salary(state: ApplicantGraphState) -> dict:
        pay, years = state.get("desired_pay"), state.get("years_of_exp")
        if pay is None or not pay.usable or years is None:
            # Unusable base pay or unknown years: not attempted.
            return {"salary": None, "salary_status": "not_applicable"}
        lookup = {"years": years, "base_pay": pay.amount}
        try:
            check, attempts = await call(
                settings.io_retry,
                deps.sleep,
                deps.salary.salary_band,
                years,
                pay.amount,
            )
        except RetryExhausted as e:
            return {
                "salary": None,
                "salary_status": "failed",
                "salary_retry": SalaryRetry(
                    attempts=e.attempts, error=e.error_type, **lookup
                ),
            }
        return {
            "salary": check,
            "salary_status": "success",
            "salary_retry": SalaryRetry(attempts=attempts, **lookup),
        }

    async def run_consensus(state: ApplicantGraphState, config) -> dict:
        out = await consensus_graph.ainvoke(state, config)
        update = {k: out[k] for k in _CONSENSUS_KEYS if k in out}
        # Only Deep Agent exploration changes these; only then are they handed back.
        for key in ("ledger", "explorations"):
            if key in out and out[key] != state.get(key):
                update[key] = out[key]
        for key in ("disagreements", "system_issues"):  # append-only: send the delta
            if new := out.get(key, [])[len(state.get(key, [])) :]:
                update[key] = new
        return update

    def settle(state: ApplicantGraphState) -> dict:
        """Close a supplement pass: record which Unknowns remain."""
        if not state.get("focus"):
            return {}
        record = state["supplement"]
        return {
            "focus": [],
            "supplement": record.model_copy(
                update={"unknown_after": unknown_criteria(state)}
            ),
        }

    def needs_supplement(state: ApplicantGraphState) -> bool:
        """Unknown ∧ portfolio ∧ under max_supplements ∧ portfolio not read yet.

        An application has one portfolio. Once it is in the ledger a second
        pass would read the same document again: the ledger refuses it, the
        pass would be recorded as failed and overwrite the first pass's record.
        So max_supplements is an upper bound, and one portfolio means one pass.
        """
        record = state["supplement"]
        return bool(
            not state.get("system_issues")
            and unknown_criteria(state)
            and record.submitted
            and not record.failed
            and record.ran < state["policy"].max_supplements
            and not any(d.kind == "포트폴리오" for d in state["ledger"].documents)
        )

    async def supplement(state: ApplicantGraphState) -> dict:
        record, unknown = state["supplement"], unknown_criteria(state)
        app = state["application"]
        try:
            portfolio = await masked_document(app.portfolio_ref, "포트폴리오", app.name)
            ledger, extraction = await extract_into(state, state["ledger"], portfolio)
        except (RetryExhausted, LedgerRejected, ValidationError):
            # Keep the existing evaluation; a failed supplement adds nothing.
            return {
                "supplement": SupplementRecord(
                    submitted=True,
                    ran=record.ran + 1,
                    failed=True,
                    unknown_before=unknown,
                    unknown_after=unknown,
                )
            }
        return {
            "ledger": ledger,
            "supplement": SupplementRecord(
                submitted=True,
                ran=record.ran + 1,
                unknown_before=unknown,
                added_fact_ids=[f.id for f in extraction.facts],
            ),
            "focus": unknown,
            "consensus_round": state["consensus_round"] + 1,
        }

    def finalize(state: ApplicantGraphState) -> dict:
        """Close the salary lookup, then the domain's scoring node.

        ``pending`` lives only during a run: an applicant that stopped before
        the lookup (its years or pay were never read) ends as not_applicable,
        so no final result carries pending.
        """
        status = state.get("salary_status", "pending")
        if status == "pending":
            status = "not_applicable"
        return score_and_store({**state, "salary_status": status}) | {
            "salary_status": status
        }

    def after(step: str):
        def route(state: ApplicantGraphState) -> str:
            return "finalize" if state.get("system_issues") else step

        return route

    graph = StateGraph(ApplicantGraphState)
    graph.add_node("intake", intake)
    graph.add_node("extract", extract)
    graph.add_node("salary", salary)
    graph.add_node("consensus", run_consensus)
    graph.add_node("settle", settle)
    graph.add_node("supplement", supplement)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "intake")
    graph.add_conditional_edges("intake", after("extract"), ["extract", "finalize"])
    graph.add_conditional_edges("extract", after("salary"), ["salary", "finalize"])
    graph.add_edge("salary", "consensus")
    graph.add_edge("consensus", "settle")
    graph.add_conditional_edges(
        "settle",
        lambda s: "supplement" if needs_supplement(s) else "finalize",
        ["supplement", "finalize"],
    )
    graph.add_conditional_edges(
        "supplement",
        lambda s: "finalize" if s["supplement"].failed else "consensus",
        ["consensus", "finalize"],
    )
    graph.add_edge("finalize", END)
    return graph.compile()


class LedgerRejected(Exception):
    """Extraction kept failing the ledger check."""


def _issue(stage, detail: str, error: RetryExhausted) -> dict:
    return {
        "system_issues": [
            SystemIssue(stage=stage, detail=detail, retries=error.attempts - 1)
        ]
    }
