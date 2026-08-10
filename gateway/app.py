"""Dify-compatible retrieval adapter for a local RAGFlow instance."""

from __future__ import annotations

import logging
import os
import re
import secrets
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
import yaml
from fastapi import FastAPI, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field


LOGGER = logging.getLogger(__name__)
RETRIEVAL_PATH = "/api/v1/retrieval"
HTTP_TIMEOUT = httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=5.0)
FRONT_MATTER_PATTERN = re.compile(
    r"\A\ufeff?\s*---\s*\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL
)
EVIDENCE_KEYS = frozenset(
    {
        "evidence_id",
        "source_type",
        "repo_name",
        "file_path",
        "language",
        "line_start",
        "line_end",
        "source_commit",
        "commit_sha",
        "author",
        "commit_date",
        "date",
        "subject",
        "changed_files",
    }
)
UPSTREAM_METADATA_KEYS = (
    "dataset_id",
    "document_id",
    "positions",
    "page",
    "page_num",
    "page_number",
    "doc_type_kwd",
    "image_id",
    "important_keywords",
    "row_id",
    "mom_id",
    "tag_kwd",
    "term_similarity",
    "vector_similarity",
)


class ConfigurationError(RuntimeError):
    """Raised when required adapter configuration is invalid."""


class UpstreamPayloadError(RuntimeError):
    """Raised when RAGFlow returns an unusable success payload."""


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime settings loaded from environment variables."""

    ragflow_base_url: str
    ragflow_api_key: str
    ragflow_dataset_ids: tuple[str, ...]
    adapter_api_key: str

    @classmethod
    def from_env(cls) -> Settings:
        required_names = (
            "RAGFLOW_BASE_URL",
            "RAGFLOW_API_KEY",
            "RAGFLOW_DATASET_IDS",
            "ADAPTER_API_KEY",
        )
        values = {name: os.getenv(name, "").strip() for name in required_names}
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise ConfigurationError(
                "Missing required environment variables: " + ", ".join(missing)
            )

        base_url = values["RAGFLOW_BASE_URL"].rstrip("/")
        parsed_url = urlparse(base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ConfigurationError(
                "RAGFLOW_BASE_URL must be an absolute HTTP or HTTPS URL."
            )

        dataset_ids = tuple(
            dataset_id.strip()
            for dataset_id in values["RAGFLOW_DATASET_IDS"].split(",")
            if dataset_id.strip()
        )
        if not dataset_ids:
            raise ConfigurationError(
                "RAGFLOW_DATASET_IDS must contain at least one dataset ID."
            )

        return cls(
            ragflow_base_url=base_url,
            ragflow_api_key=values["RAGFLOW_API_KEY"],
            ragflow_dataset_ids=dataset_ids,
            adapter_api_key=values["ADAPTER_API_KEY"],
        )


class RetrievalSetting(BaseModel):
    model_config = ConfigDict(extra="ignore")

    top_k: int = Field(ge=1, le=20, strict=True)
    score_threshold: float


class RetrievalRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    knowledge_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    retrieval_setting: RetrievalSetting


class RetrievalRecord(BaseModel):
    content: str
    score: float
    title: str
    metadata: dict[str, Any]


class RetrievalResponse(BaseModel):
    records: list[RetrievalRecord]


def _authenticate(authorization: str | None, expected_api_key: str) -> None:
    if authorization is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    scheme, separator, token = authorization.partition(" ")
    if (
        not separator
        or scheme.lower() != "bearer"
        or not token
        or not secrets.compare_digest(token, expected_api_key)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _extract_chunks(payload: Any) -> list[Mapping[str, Any]]:
    if not isinstance(payload, Mapping):
        raise UpstreamPayloadError("RAGFlow returned a non-object JSON payload.")

    if "code" in payload and payload["code"] not in (0, "0"):
        raise UpstreamPayloadError(
            f"RAGFlow reported failure code {payload['code']!s}."
        )

    data = payload.get("data")
    chunks: Any
    if isinstance(data, Mapping):
        # RAGFlow v0.26.4 uses data.chunks. Some older responses used records.
        chunks = data.get("chunks", data.get("records"))
    elif isinstance(data, list):
        # Compatibility with older/bare retrieval payloads.
        chunks = data
    else:
        chunks = payload.get("chunks", payload.get("records"))

    if chunks is None:
        raise UpstreamPayloadError("RAGFlow response does not contain retrieval chunks.")
    if not isinstance(chunks, list):
        raise UpstreamPayloadError("RAGFlow retrieval chunks must be a list.")
    if not all(isinstance(chunk, Mapping) for chunk in chunks):
        raise UpstreamPayloadError("RAGFlow returned an invalid chunk entry.")
    return chunks


def _extract_evidence(content: str) -> dict[str, Any]:
    match = FRONT_MATTER_PATTERN.match(content)
    if match is None:
        return {}

    try:
        front_matter = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return {}
    if not isinstance(front_matter, Mapping):
        return {}

    return {
        str(key): value
        for key, value in front_matter.items()
        if str(key) in EVIDENCE_KEYS
        and isinstance(value, (str, int, float, bool, list, dict))
    }


def _pages_from_positions(positions: Any) -> int | list[int] | None:
    if not isinstance(positions, list):
        return None

    pages: list[int] = []
    for position in positions:
        if isinstance(position, (list, tuple)) and position:
            page = position[0]
            if isinstance(page, int) and not isinstance(page, bool) and page not in pages:
                pages.append(page)
    if len(pages) == 1:
        return pages[0]
    return pages or None


def _score_from_chunk(chunk: Mapping[str, Any]) -> float:
    raw_score = chunk.get("similarity", chunk.get("score", 0.0))
    if raw_score is None:
        return 0.0
    if isinstance(raw_score, bool):
        raise UpstreamPayloadError("RAGFlow returned an invalid chunk score.")
    try:
        return float(raw_score)
    except (TypeError, ValueError) as exc:
        raise UpstreamPayloadError("RAGFlow returned an invalid chunk score.") from exc


def _chunk_to_record(chunk: Mapping[str, Any]) -> RetrievalRecord:
    # v0.26.4 uses content/similarity/document_keyword/id. Fallbacks cover
    # older documented names and already-normalized records.
    raw_content = chunk.get("content", chunk.get("text", ""))
    content = raw_content if isinstance(raw_content, str) else str(raw_content or "")

    raw_title = next(
        (
            chunk.get(key)
            for key in ("document_keyword", "document_name", "doc_name", "title")
            if chunk.get(key)
        ),
        None,
    )
    title = str(raw_title or chunk.get("document_id") or "Untitled")

    metadata = {
        key: chunk[key]
        for key in UPSTREAM_METADATA_KEYS
        if key in chunk and chunk[key] is not None
    }
    chunk_id = chunk.get("chunk_id", chunk.get("id"))
    if chunk_id is not None:
        metadata["chunk_id"] = chunk_id

    if not any(key in metadata for key in ("page", "page_num", "page_number")):
        derived_page = _pages_from_positions(metadata.get("positions"))
        if derived_page is not None:
            metadata["page"] = derived_page

    # Evidence front matter is copied into metadata without changing content.
    metadata.update(_extract_evidence(content))
    return RetrievalRecord(
        content=content,
        score=_score_from_chunk(chunk),
        title=title,
        metadata=metadata,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create an adapter application, optionally with explicit test settings."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        runtime_settings = settings or Settings.from_env()
        application.state.settings = runtime_settings
        application.state.ragflow_client = httpx.AsyncClient(
            base_url=runtime_settings.ragflow_base_url,
            timeout=HTTP_TIMEOUT,
            headers={"Authorization": f"Bearer {runtime_settings.ragflow_api_key}"},
        )
        try:
            yield
        finally:
            await application.state.ragflow_client.aclose()

    application = FastAPI(title="Dify-RAGFlow Adapter", lifespan=lifespan)

    @application.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @application.post("/retrieval", response_model=RetrievalResponse)
    async def retrieval(
        body: RetrievalRequest,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> RetrievalResponse:
        runtime_settings: Settings = request.app.state.settings
        _authenticate(authorization, runtime_settings.adapter_api_key)

        upstream_body = {
            "question": body.query,
            "dataset_ids": list(runtime_settings.ragflow_dataset_ids),
            "page": 1,
            "page_size": body.retrieval_setting.top_k,
            "similarity_threshold": body.retrieval_setting.score_threshold,
            "top_k": body.retrieval_setting.top_k,
        }
        client: httpx.AsyncClient = request.app.state.ragflow_client
        try:
            upstream_response = await client.post(RETRIEVAL_PATH, json=upstream_body)
        except httpx.TimeoutException as exc:
            LOGGER.warning("RAGFlow retrieval timed out.")
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="RAGFlow retrieval timed out.",
            ) from exc
        except httpx.RequestError as exc:
            LOGGER.warning("RAGFlow retrieval request failed: %s", type(exc).__name__)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Unable to reach RAGFlow.",
            ) from exc

        if not upstream_response.is_success:
            LOGGER.warning(
                "RAGFlow retrieval returned HTTP %d.", upstream_response.status_code
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=(
                    "RAGFlow retrieval returned HTTP "
                    f"{upstream_response.status_code}."
                ),
            )

        try:
            payload = upstream_response.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="RAGFlow returned invalid JSON.",
            ) from exc

        try:
            chunks = _extract_chunks(payload)
            records = [
                _chunk_to_record(chunk)
                for chunk in chunks[: body.retrieval_setting.top_k]
            ]
        except UpstreamPayloadError as exc:
            LOGGER.warning("Invalid RAGFlow retrieval payload: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=str(exc),
            ) from exc

        return RetrievalResponse(records=records)

    return application


app = create_app()
