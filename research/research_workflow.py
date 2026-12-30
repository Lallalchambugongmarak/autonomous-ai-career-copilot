"""Connect research drafts, optional source retrieval, and verification status."""

from dataclasses import asdict

from research.research_agent import run_research_task
from research.source_retriever import retrieve_source
from verification.research_verifier import review_research_draft
from verification.evidence_models import (
    SourceEvidence,
    assess_provided_evidence,
)

MAX_SOURCE_URLS = 5


def _retrieve_sources(source_urls: tuple[str, ...]) -> list[dict]:
    """Retrieve explicitly supplied URLs without treating them as verified evidence."""
    results = []

    for url in source_urls:
        try:
            result = retrieve_source(url)
            results.append(result.to_dict())
        except Exception as exc:
            # A retrieval failure must not discard the research draft.
            results.append({
                "source_url": url,
                "final_url": None,
                "retrieval_status": "retrieval_error",
                "title": "",
                "content": "",
                "content_type": None,
                "error": f"Retrieval failed: {type(exc).__name__}",
                "independently_verified": False,
            })

    return results


def run_research_workflow(
    task,
    client,
    *,
    claim: str | None = None,
    evidence: tuple[SourceEvidence, ...] = (),
    source_urls: tuple[str, ...] = (),
) -> dict:
    """Generate a draft, optionally retrieve URLs, and assess supplied evidence.

    Retrieved pages remain separate from SourceEvidence. Retrieval alone
    does not establish whether a source supports or contradicts a claim.
    """

    if claim is None and evidence:
        raise ValueError(
            "A claim is required when evidence is supplied."
        )

    if not isinstance(source_urls, tuple):
        raise ValueError("source_urls must be a tuple of URL strings.")

    if len(source_urls) > MAX_SOURCE_URLS:
        raise ValueError(
            f"No more than {MAX_SOURCE_URLS} source URLs may be supplied."
        )

    if any(
        not isinstance(url, str) or not url.strip()
        for url in source_urls
    ):
        raise ValueError(
            "Every source URL must be a non-empty string."
        )

    if len(set(source_urls)) != len(source_urls):
        raise ValueError("Duplicate source URLs are not allowed.")

    research_result = run_research_task(task=task, client=client)

    verification = review_research_draft(
        task_id=research_result["task_id"],
        draft=research_result["content"],
    )

    evidence_assessment = None
    if claim is not None:
        assessment = assess_provided_evidence(
            claim=claim,
            evidence=evidence,
        )
        evidence_assessment = asdict(assessment)

    retrieved_sources = _retrieve_sources(source_urls)

    return {
        **research_result,
        "status": verification["status"],
        "independently_verified": False,
        "verification": verification,
        "evidence_assessment": evidence_assessment,
        "retrieved_sources": retrieved_sources,
    }
