from __future__ import annotations

import json
from collections.abc import Iterator

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from gateway.app import HTTP_TIMEOUT, Settings, create_app


BASE_URL = "http://ragflow.test:9380"
RETRIEVAL_URL = f"{BASE_URL}/api/v1/retrieval"
ADAPTER_API_KEY = "adapter-test-key"
RAGFLOW_API_KEY = "ragflow-test-key"
AUTH_HEADERS = {"Authorization": f"Bearer {ADAPTER_API_KEY}"}


@pytest.fixture
def settings() -> Settings:
    return Settings(
        ragflow_base_url=BASE_URL,
        ragflow_api_key=RAGFLOW_API_KEY,
        ragflow_dataset_ids=("dataset-a", "dataset-b"),
        adapter_api_key=ADAPTER_API_KEY,
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def retrieval_body(*, top_k: int = 3) -> dict[str, object]:
    return {
        "knowledge_id": "dify-knowledge-id",
        "query": "Where is the log parsed?",
        "retrieval_setting": {
            "top_k": top_k,
            "score_threshold": 0.42,
        },
    }


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@respx.mock
def test_retrieval_maps_v0264_chunks_and_evidence(client: TestClient) -> None:
    route = respx.post(RETRIEVAL_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "chunks": [
                        {
                            "content": (
                                "---\n"
                                'evidence_id: "source_code:loghound:abc:src/app.py:4-9"\n'
                                "source_type: source_code\n"
                                'repo_name: "loghound"\n'
                                'file_path: "src/app.py"\n'
                                "line_start: 4\n"
                                "line_end: 9\n"
                                'source_commit: "abc"\n'
                                "---\n"
                                "```python\nprint('preserved')\n```\n"
                            ),
                            "similarity": 0.91,
                            "document_keyword": "app.py.md",
                            "dataset_id": "dataset-a",
                            "document_id": "document-1",
                            "id": "chunk-1",
                            "positions": [[2, 10, 20, 30, 40]],
                            "vector_similarity": 0.88,
                            "term_similarity": 0.03,
                        }
                    ],
                    "total": 1,
                },
            },
        )
    )

    response = client.post("/retrieval", headers=AUTH_HEADERS, json=retrieval_body())

    assert response.status_code == 200
    assert route.called
    upstream_request = route.calls[0].request
    assert upstream_request.headers["Authorization"] == f"Bearer {RAGFLOW_API_KEY}"
    upstream_json = json.loads(upstream_request.content)
    assert upstream_json == {
        "question": "Where is the log parsed?",
        "dataset_ids": ["dataset-a", "dataset-b"],
        "page": 1,
        "page_size": 3,
        "similarity_threshold": 0.42,
        "top_k": 3,
    }

    records = response.json()["records"]
    assert len(records) == 1
    record = records[0]
    assert record["content"].endswith("```python\nprint('preserved')\n```\n")
    assert record["score"] == pytest.approx(0.91)
    assert record["title"] == "app.py.md"
    assert record["metadata"] == {
        "dataset_id": "dataset-a",
        "document_id": "document-1",
        "positions": [[2, 10, 20, 30, 40]],
        "vector_similarity": 0.88,
        "term_similarity": 0.03,
        "chunk_id": "chunk-1",
        "page": 2,
        "evidence_id": "source_code:loghound:abc:src/app.py:4-9",
        "source_type": "source_code",
        "repo_name": "loghound",
        "file_path": "src/app.py",
        "line_start": 4,
        "line_end": 9,
        "source_commit": "abc",
    }


@respx.mock
def test_retrieval_accepts_legacy_record_fields(client: TestClient) -> None:
    respx.post(RETRIEVAL_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "code": "0",
                "records": [
                    {
                        "text": "legacy content",
                        "score": "0.73",
                        "title": "legacy title",
                        "chunk_id": "legacy-chunk",
                        "dataset_id": "dataset-a",
                        "document_id": "document-old",
                        "page_number": 7,
                    }
                ],
            },
        )
    )

    response = client.post("/retrieval", headers=AUTH_HEADERS, json=retrieval_body())

    assert response.status_code == 200
    assert response.json() == {
        "records": [
            {
                "content": "legacy content",
                "score": 0.73,
                "title": "legacy title",
                "metadata": {
                    "dataset_id": "dataset-a",
                    "document_id": "document-old",
                    "page_number": 7,
                    "chunk_id": "legacy-chunk",
                },
            }
        ]
    }


@respx.mock
def test_retrieval_returns_empty_records(client: TestClient) -> None:
    respx.post(RETRIEVAL_URL).mock(
        return_value=httpx.Response(
            200, json={"code": 0, "data": {"chunks": [], "total": 0}}
        )
    )

    response = client.post("/retrieval", headers=AUTH_HEADERS, json=retrieval_body())

    assert response.status_code == 200
    assert response.json() == {"records": []}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer wrong-key"},
    ],
)
def test_retrieval_rejects_missing_or_invalid_credentials(
    client: TestClient, headers: dict[str, str]
) -> None:
    response = client.post("/retrieval", headers=headers, json=retrieval_body())

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("upstream_status", [400, 401, 404, 500, 503])
@respx.mock
def test_retrieval_reports_upstream_http_errors(
    client: TestClient, upstream_status: int
) -> None:
    respx.post(RETRIEVAL_URL).mock(
        return_value=httpx.Response(upstream_status, text="upstream detail")
    )

    response = client.post("/retrieval", headers=AUTH_HEADERS, json=retrieval_body())

    assert response.status_code == 502
    assert response.json() == {
        "detail": f"RAGFlow retrieval returned HTTP {upstream_status}."
    }
    assert RAGFLOW_API_KEY not in response.text
    assert ADAPTER_API_KEY not in response.text


@respx.mock
def test_retrieval_reports_ragflow_business_error(client: TestClient) -> None:
    respx.post(RETRIEVAL_URL).mock(
        return_value=httpx.Response(
            200, json={"code": 102, "message": "dataset unavailable", "data": None}
        )
    )

    response = client.post("/retrieval", headers=AUTH_HEADERS, json=retrieval_body())

    assert response.status_code == 502
    assert response.json() == {"detail": "RAGFlow reported failure code 102."}


@respx.mock
def test_retrieval_reports_timeout(client: TestClient) -> None:
    respx.post(RETRIEVAL_URL).mock(side_effect=httpx.ReadTimeout("too slow"))

    response = client.post("/retrieval", headers=AUTH_HEADERS, json=retrieval_body())

    assert response.status_code == 504
    assert response.json() == {"detail": "RAGFlow retrieval timed out."}


@pytest.mark.parametrize("top_k", [0, 21, -1])
def test_retrieval_rejects_out_of_range_top_k(
    client: TestClient, top_k: int
) -> None:
    response = client.post(
        "/retrieval", headers=AUTH_HEADERS, json=retrieval_body(top_k=top_k)
    )

    assert response.status_code == 422


def test_retrieval_rejects_non_integer_top_k(client: TestClient) -> None:
    body = retrieval_body()
    body["retrieval_setting"]["top_k"] = "3"  # type: ignore[index]

    response = client.post("/retrieval", headers=AUTH_HEADERS, json=body)

    assert response.status_code == 422


def test_http_timeout_has_explicit_connect_and_read_values() -> None:
    assert HTTP_TIMEOUT.connect == 5.0
    assert HTTP_TIMEOUT.read == 30.0


def test_startup_rejects_missing_environment_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "RAGFLOW_BASE_URL",
        "RAGFLOW_API_KEY",
        "RAGFLOW_DATASET_IDS",
        "ADAPTER_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(RuntimeError, match="Missing required environment variables"):
        with TestClient(create_app()):
            pass
