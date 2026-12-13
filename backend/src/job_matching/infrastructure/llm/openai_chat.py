"""OpenAI chat model for the judges, the conflict reviewer and the question drafter.

Builds a LangChain ChatOpenAI on the Responses API (OpenAI's recommended API for
reasoning models; structured output goes as a JSON schema text format). Nothing
here calls OpenAI: the first request happens when the graph asks a question.

SDK retries are off: the graph retries model calls itself (GraphSettings.llm_retry),
so one failed call is not retried twice.
"""

from langchain_openai import ChatOpenAI
from pydantic import SecretStr

REASONING_EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")


def build_openai_chat_model(
    *,
    model: str,
    reasoning_effort: str,
    api_key: str,
    timeout_seconds: float | None = None,
) -> ChatOpenAI:
    if reasoning_effort not in REASONING_EFFORTS:
        raise ValueError(
            f"reasoning effort must be one of {', '.join(REASONING_EFFORTS)}"
        )
    return ChatOpenAI(
        model=model,
        reasoning={"effort": reasoning_effort},
        use_responses_api=True,
        api_key=SecretStr(api_key),
        timeout=timeout_seconds,
        max_retries=0,
        # Applicant text must not be kept on the provider side for later retrieval.
        store=False,
    )
