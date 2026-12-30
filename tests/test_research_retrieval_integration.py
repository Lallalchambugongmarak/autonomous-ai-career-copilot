
import pytest

from research import research_workflow


class FakeResearchAgent:
    def __init__(self):
        self.calls = 0

    def __call__(self, *, task, client):
        self.calls += 1
        return {
            "task_id": task["task_id"],
            "content": "A research draft for integration testing.",
            "independently_verified": False,
        }


def install_fake_agent(monkeypatch):
    agent = FakeResearchAgent()
    monkeypatch.setattr(
        research_workflow,
        "run_research_task",
        agent,
    )
    return agent


def fake_retrieved_source(url, content="Example source content."):
    return {
        "source_url": url,
        "final_url": url,
        "retrieval_status": "retrieved",
        "title": "Example source",
        "content": content,
        "content_type": "text/html",
        "error": None,
        "independently_verified": False,
    }


def fake_result(url, content="Example source content."):
    data = fake_retrieved_source(url, content)
    return type(
        "FakeResult",
        (),
        {"to_dict": lambda self: data},
    )()


def test_workflow_without_source_urls_preserves_existing_behavior(
    monkeypatch,
):
    agent = install_fake_agent(monkeypatch)

    result = research_workflow.run_research_workflow(
        task={"task_id": "test-1"},
        client=object(),
    )

    assert agent.calls == 1
    assert result["content"] == (
        "A research draft for integration testing."
    )
    assert result["retrieved_sources"] == []
    assert result["independently_verified"] is False


def test_workflow_returns_retrieved_source_records(monkeypatch):
    url = "https://example.com/research"
    agent = install_fake_agent(monkeypatch)
    calls = []

    def fake_retrieve(source_url):
        calls.append(source_url)
        return fake_result(source_url)

    monkeypatch.setattr(
        research_workflow,
        "retrieve_source",
        fake_retrieve,
    )

    result = research_workflow.run_research_workflow(
        task={"task_id": "test-2"},
        client=object(),
        source_urls=(url,),
    )

    assert agent.calls == 1
    assert calls == [url]
    assert len(result["retrieved_sources"]) == 1
    assert result["retrieved_sources"][0]["source_url"] == url
    assert result["independently_verified"] is False


def test_retrieval_failure_does_not_destroy_research_draft(monkeypatch):
    url = "https://example.com/unavailable"
    install_fake_agent(monkeypatch)

    def failing_retrieve(source_url):
        raise RuntimeError("Simulated retrieval failure")

    monkeypatch.setattr(
        research_workflow,
        "retrieve_source",
        failing_retrieve,
    )

    result = research_workflow.run_research_workflow(
        task={"task_id": "test-3"},
        client=object(),
        source_urls=(url,),
    )

    assert result["content"] == (
        "A research draft for integration testing."
    )
    assert len(result["retrieved_sources"]) == 1
    assert (
        result["retrieved_sources"][0]["retrieval_status"]
        == "retrieval_error"
    )
    assert result["retrieved_sources"][0]["independently_verified"] is False
    assert result["independently_verified"] is False


def test_mixed_retrieval_results_are_preserved(monkeypatch):
    urls = (
        "https://example.com/good",
        "https://example.com/bad",
    )
    install_fake_agent(monkeypatch)

    def fake_retrieve(source_url):
        if source_url.endswith("/bad"):
            raise RuntimeError("Simulated failure")
        return fake_result(source_url)

    monkeypatch.setattr(
        research_workflow,
        "retrieve_source",
        fake_retrieve,
    )

    result = research_workflow.run_research_workflow(
        task={"task_id": "test-4"},
        client=object(),
        source_urls=urls,
    )

    assert len(result["retrieved_sources"]) == 2
    assert result["retrieved_sources"][0]["retrieval_status"] == "retrieved"
    assert (
        result["retrieved_sources"][1]["retrieval_status"]
        == "retrieval_error"
    )
    assert result["independently_verified"] is False


@pytest.mark.parametrize(
    "source_urls",
    [
        ["https://example.com"],
        ("",),
        ("https://example.com", "https://example.com"),
        (123,),
    ],
)
def test_invalid_source_url_collections_are_rejected(
    monkeypatch,
    source_urls,
):
    agent = install_fake_agent(monkeypatch)

    with pytest.raises(ValueError):
        research_workflow.run_research_workflow(
            task={"task_id": "test-invalid"},
            client=object(),
            source_urls=source_urls,
        )

    assert agent.calls == 0


def test_source_url_limit_is_enforced_before_research(monkeypatch):
    agent = install_fake_agent(monkeypatch)

    urls = tuple(
        f"https://example.com/{index}"
        for index in range(6)
    )

    with pytest.raises(ValueError):
        research_workflow.run_research_workflow(
            task={"task_id": "test-limit"},
            client=object(),
            source_urls=urls,
        )

    assert agent.calls == 0


def test_retrieved_content_is_not_independent_evidence(monkeypatch):
    url = "https://example.com/unverified"
    install_fake_agent(monkeypatch)

    def fake_retrieve(source_url):
        return fake_result(
            source_url,
            content="Unverified retrieved text.",
        )

    monkeypatch.setattr(
        research_workflow,
        "retrieve_source",
        fake_retrieve,
    )

    result = research_workflow.run_research_workflow(
        task={"task_id": "test-unverified"},
        client=object(),
        source_urls=(url,),
    )

    retrieved = result["retrieved_sources"][0]

    assert retrieved["content"] == "Unverified retrieved text."
    assert retrieved["independently_verified"] is False
    assert result["independently_verified"] is False
    assert "retrieved_sources" in result
    assert result["evidence_assessment"] is None
