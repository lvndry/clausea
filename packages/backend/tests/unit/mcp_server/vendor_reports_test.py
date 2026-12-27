from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

from src.mcp_server import vendor_reports
from src.mcp_server.server import mcp_server
from src.models.document import (
    Document,
    DocumentExtraction,
    DocumentSummary,
    EvidenceSpan,
    ExtractedDataItem,
    ExtractedTextItem,
    MetaSummary,
)
from src.models.product import Product
from src.models.product_intelligence import ProductIntelligence

DB = MagicMock()


def _document(document_id: str, **overrides: object) -> Document:
    fields = {
        "id": document_id,
        "product_id": "product_1",
        "product_ids": ["product_1"],
        "url": f"https://acme.com/{document_id}",
        "title": "Privacy Policy",
        "doc_type": "privacy_policy",
        "markdown": "We collect your email.",
        "extraction": DocumentExtraction(
            source_content_hash="hash",
            data_collected=[
                ExtractedDataItem(
                    data_type=f"Item {index}",
                    evidence=[
                        EvidenceSpan(
                            document_id=document_id,
                            url="https://acme.com/privacy",
                            quote="We collect your email.",
                            start_char=0,
                            end_char=22,
                        )
                    ],
                )
                for index in range(45)
            ],
            security_measures=[ExtractedTextItem(value="Encryption at rest")],
        ),
    }
    return Document.model_validate({**fields, **overrides})


def _intelligence(**overrides: object) -> ProductIntelligence:
    fields = {
        "product_id": "product_1",
        "product_slug": "acme",
        "overview_generated_at": datetime(2026, 6, 1, 14, 30),
        "overview": MetaSummary(
            summary="Acme collects email addresses.",
            scores=dict.fromkeys(
                (
                    "transparency",
                    "data_collection_scope",
                    "user_control",
                    "third_party_sharing",
                ),
                {"score": 5, "justification": "Stated in the policy"},
            ),
            grade="B",
            keypoints=[],
            dangers=["Shares data with advertisers"],
        ),
    }
    return ProductIntelligence.model_validate({**fields, **overrides})


@pytest.fixture
def stored() -> Iterator[dict[str, AsyncMock]]:
    product = Product(id="product_1", name="Acme", slug="acme", domains=["acme.com"])
    products = "src.services.product_service.ProductRepository"
    intelligence = "src.mcp_server.vendor_reports.ProductIntelligenceRepository"
    mocks = {
        "find_by_domain": AsyncMock(
            side_effect=lambda _db, domain: product if domain == "acme.com" else None
        ),
        "find_by_slug": AsyncMock(
            side_effect=lambda _db, slug: product if slug == "acme" else None
        ),
        "get_for_overview": AsyncMock(return_value=_intelligence()),
        "jobs": AsyncMock(return_value=[]),
        "find_document": AsyncMock(return_value=_document("doc_1")),
    }
    with (
        patch(f"{products}.find_by_domain", mocks["find_by_domain"]),
        patch(f"{products}.find_by_slug", mocks["find_by_slug"]),
        patch(f"{products}.get_document_counts", AsyncMock(return_value={"total": 1})),
        patch(f"{products}.get_document_types", AsyncMock(return_value={"privacy_policy": 1})),
        patch(
            "src.repositories.document_repository.DocumentRepository.get_compliance_status_by_product",
            AsyncMock(return_value=[]),
        ),
        patch(f"{intelligence}.get_for_overview", mocks["get_for_overview"]),
        patch(
            "src.mcp_server.vendor_reports.PipelineRepository.find_by_product_slug", mocks["jobs"]
        ),
        patch(
            "src.mcp_server.vendor_reports.DocumentRepository.find_by_id", mocks["find_document"]
        ),
    ):
        yield mocks


@pytest.mark.asyncio
async def test_check_vendor_returns_the_grade_for_a_url(stored: dict[str, AsyncMock]) -> None:
    result = await vendor_reports.check_vendor(DB, "https://app.acme.com/login")

    assert result.status == "ready"
    assert result.slug == "acme"
    assert result.grade == "B"
    assert result.analyzed_on == date(2026, 6, 1)


@pytest.mark.asyncio
async def test_check_vendor_reports_unknown_vendor(stored: dict[str, AsyncMock]) -> None:
    result = await vendor_reports.check_vendor(DB, "unknown.com")

    assert result.status == "not_indexed"
    assert result.slug is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("intelligence", "job_statuses", "expected"),
    [
        (_intelligence(thin_evidence=True), ["thin_evidence"], "insufficient_evidence"),
        (_intelligence(overview=None), ["crawling"], "analyzing"),
        (None, ["failed"], "not_indexed"),
    ],
)
async def test_check_vendor_without_a_report_never_shows_a_grade(
    stored: dict[str, AsyncMock],
    intelligence: ProductIntelligence | None,
    job_statuses: list[str],
    expected: str,
) -> None:
    stored["get_for_overview"].return_value = intelligence
    stored["jobs"].return_value = [MagicMock(status=status) for status in job_statuses]

    result = await vendor_reports.check_vendor(DB, "acme.com")

    assert result.status == expected
    assert result.grade is None


@pytest.mark.asyncio
async def test_vendor_report_refuses_thin_evidence(stored: dict[str, AsyncMock]) -> None:
    stored["get_for_overview"].return_value = _intelligence(thin_evidence=True)

    with pytest.raises(ToolError, match="too few policy documents"):
        await vendor_reports.get_vendor_report(DB, "acme")


@pytest.mark.asyncio
async def test_evidence_pages_cover_every_fact_once(stored: dict[str, AsyncMock]) -> None:
    first = await vendor_reports.get_evidence(DB, "acme", "doc_1")
    assert first.next_offset is not None
    second = await vendor_reports.get_evidence(DB, "acme", "doc_1", offset=first.next_offset)

    assert first.total_facts == 46
    assert second.next_offset is None
    names = [str(fact.details) for fact in [*first.facts, *second.facts]]
    assert len(names) == len(set(names)) == 46
    assert first.facts[0].quotes[0].text == "We collect your email."
    assert first.facts[0].quotes[0].verified


@pytest.mark.asyncio
async def test_evidence_can_be_limited_to_one_category(stored: dict[str, AsyncMock]) -> None:
    result = await vendor_reports.get_evidence(DB, "acme", "doc_1", category="security_measures")

    assert [fact.details for fact in result.facts] == [{"value": "Encryption at rest"}]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "document",
    [
        None,
        _document("doc_1", product_id="other", product_ids=["other"]),
        _document("doc_1", doc_type="other"),
        _document("doc_1", extraction=None),
    ],
    ids=["missing", "other vendor", "not a core document", "not extracted"],
)
async def test_evidence_is_refused_without_generating_it(
    stored: dict[str, AsyncMock], document: Document | None
) -> None:
    stored["find_document"].return_value = document

    with (
        patch("src.llm.acompletion_with_fallback", AsyncMock()) as llm_call,
        pytest.raises(ToolError),
    ):
        await vendor_reports.get_evidence(DB, "acme", "doc_1")
    llm_call.assert_not_awaited()


@pytest.fixture
def agent_database() -> Iterator[None]:
    @asynccontextmanager
    async def fake_session() -> AsyncIterator[MagicMock]:
        yield DB

    with patch("src.mcp_server.server.db_session", fake_session):
        yield


@pytest.mark.asyncio
async def test_agent_sees_tool_errors_it_can_act_on(
    stored: dict[str, AsyncMock], agent_database: None
) -> None:
    async with Client(mcp_server) as client:
        tools = (await client.list_tools()).tools
        result = await client.call_tool("get_vendor_report", {"slug": "missing"})

    assert {tool.name for tool in tools} == {"check_vendors", "get_vendor_report", "get_evidence"}
    assert all(tool.annotations and tool.annotations.read_only_hint for tool in tools)
    assert result.is_error
    assert "check_vendors" in result.content[0].text


@pytest.mark.asyncio
async def test_results_satisfy_the_schema_that_strict_clients_enforce(
    stored: dict[str, AsyncMock], agent_database: None
) -> None:
    documents = [
        DocumentSummary.from_document(_document("doc_1", effective_date=datetime(2026, 1, 2, 9)))
    ]
    calls = {
        "check_vendors": {"domains": ["acme.com", "unknown.com"]},
        "get_vendor_report": {"slug": "acme"},
        "get_evidence": {"slug": "acme", "document_id": "doc_1"},
    }
    with (
        patch(
            "src.mcp_server.vendor_reports.load_product_topic_report", AsyncMock(return_value=None)
        ),
        patch(
            "src.services.product_service.ProductService.get_product_documents",
            AsyncMock(return_value=documents),
        ),
    ):
        async with Client(mcp_server) as client:
            schemas = {tool.name: tool.output_schema for tool in (await client.list_tools()).tools}
            for name, arguments in calls.items():
                result = await client.call_tool(name, arguments)
                assert not result.is_error
                Draft202012Validator(schemas[name], format_checker=FormatChecker()).validate(
                    result.structured_content
                )

    assert "date-time" not in str(schemas)
