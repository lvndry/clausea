"""Read-only vendor policy lookups returned by the MCP tools."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, get_args

from mcp.server.mcpserver.exceptions import ToolError
from motor.core import AgnosticDatabase
from pydantic import BaseModel, Field

from src.models.document import CORE_DOC_TYPES, DocumentExtraction, ProductOverview
from src.models.pipeline_job import TERMINAL_PIPELINE_STATUSES
from src.models.product import Product
from src.models.product_intelligence import ProductIntelligence
from src.models.topic_report import ProductTopicReport, TopicReportItem
from src.repositories.document_repository import DocumentRepository
from src.repositories.pipeline_repository import PipelineRepository
from src.repositories.product_intelligence_repository import ProductIntelligenceRepository
from src.services.product_service import ProductService
from src.services.service_factory import create_product_service
from src.services.topic_report_loader import load_product_topic_report
from src.utils.domain import extract_domain

MAX_FINDINGS_PER_TOPIC = 3
MAX_FACTS_PER_PAGE = 40

# The report already carries these as concerns and protections.
TOPICS_COVERED_ELSEWHERE = {"dangers", "benefits", "recommended_actions"}

VendorStatus = Literal["ready", "insufficient_evidence", "analyzing", "not_indexed"]

EvidenceCategory = Literal[
    "data_collected",
    "data_purposes",
    "retention_policies",
    "security_measures",
    "cookies_and_trackers",
    "third_party_details",
    "international_transfers",
    "government_access",
    "corporate_family_sharing",
    "user_rights",
    "consent_mechanisms",
    "account_lifecycle",
    "ai_usage",
    "children_policy",
    "liability",
    "dispute_resolution",
    "content_ownership",
    "scope_expansion",
    "indemnification",
    "termination_consequences",
    "dangers",
    "benefits",
]


class VendorCheck(BaseModel):
    """Whether Clausea covers one vendor, with its headline result."""

    domain: str
    status: VendorStatus
    slug: str | None = None
    name: str | None = None
    grade: str | None = None
    verdict: str | None = None
    summary: str | None = None
    analyzed_on: date | None = None
    report_url: str | None = None


class VendorCheckResult(BaseModel):
    vendors: list[VendorCheck]


class Quote(BaseModel):
    """Verbatim policy text supporting a finding."""

    text: str
    document_id: str
    document_url: str | None = None
    section: str | None = None
    verified: bool = Field(description="True when the quote was located in the source document.")


class Finding(BaseModel):
    statement: str
    quote: Quote | None = None


class TopicSummary(BaseModel):
    topic: str
    stance: str
    rationale: str | None = None
    findings: list[Finding]
    total_findings: int
    conflicts: list[str]


class PolicyDocument(BaseModel):
    """A source document whose id can be passed to get_evidence."""

    document_id: str
    title: str | None = None
    doc_type: str
    url: str
    effective_date: date | None = None


class VendorReport(BaseModel):
    slug: str
    name: str
    company: str | None = None
    grade: str | None = None
    grade_justification: str | None = None
    verdict: str | None = None
    summary: str
    data_collected: list[str]
    third_party_sharing: str | None = None
    concerns: list[str]
    protections: list[str]
    topics: list[TopicSummary]
    documents: list[PolicyDocument]
    analyzed_on: date | None = None
    report_url: str


class EvidenceFact(BaseModel):
    category: str
    details: dict[str, Any]
    quotes: list[Quote]


class DocumentEvidence(BaseModel):
    document_id: str
    title: str | None = None
    doc_type: str
    url: str
    facts: list[EvidenceFact]
    total_facts: int
    next_offset: int | None = Field(
        default=None, description="Pass as offset to read the next page; null on the last page."
    )


def _to_date(moment: datetime | None) -> date | None:
    return moment.date() if moment else None


def _report_url(slug: str) -> str:
    return f"https://clausea.co/products/{slug}"


async def _load_overview(
    db: AgnosticDatabase,
    product_service: ProductService,
    product: Product,
    intelligence: ProductIntelligence | None,
) -> ProductOverview | None:
    if intelligence is None or intelligence.thin_evidence:
        return None
    return await product_service.get_product_overview(
        db, product.slug, product=product, intelligence=intelligence
    )


async def _is_being_analyzed(db: AgnosticDatabase, slug: str) -> bool:
    jobs = await PipelineRepository().find_by_product_slug(db, slug)
    return any(job.status not in TERMINAL_PIPELINE_STATUSES for job in jobs)


async def check_vendor(db: AgnosticDatabase, domain: str) -> VendorCheck:
    product_service = create_product_service()
    root_domain = extract_domain(domain).strip(".")
    product = await product_service.find_by_domain_variant(db, root_domain)
    if product is None:
        return VendorCheck(domain=domain, status="not_indexed")

    intelligence = await ProductIntelligenceRepository().get_for_overview(db, product_id=product.id)
    overview = await _load_overview(db, product_service, product, intelligence)
    if overview is not None:
        return VendorCheck(
            domain=domain,
            status="ready",
            slug=product.slug,
            name=product.name,
            grade=overview.grade,
            verdict=overview.verdict,
            summary=overview.one_line_summary,
            analyzed_on=_to_date(overview.last_updated),
            report_url=_report_url(product.slug),
        )

    status: VendorStatus = "not_indexed"
    if await _is_being_analyzed(db, product.slug):
        status = "analyzing"
    elif product.thin_evidence or (intelligence is not None and intelligence.thin_evidence):
        status = "insufficient_evidence"
    return VendorCheck(domain=domain, status=status, slug=product.slug, name=product.name)


def _summarize_topic(topic: TopicReportItem) -> TopicSummary:
    findings = []
    for finding in topic.findings[:MAX_FINDINGS_PER_TOPIC]:
        citation = finding.citations[0] if finding.citations else None
        quote = None
        if citation is not None:
            quote = Quote(
                text=citation.quote,
                document_id=citation.document_id,
                document_url=citation.document_url,
                section=citation.section_title,
                verified=citation.verified,
            )
        findings.append(Finding(statement=finding.value, quote=quote))
    return TopicSummary(
        topic=topic.topic,
        stance=topic.stance,
        rationale=topic.rationale,
        findings=findings,
        total_findings=len(topic.findings),
        conflicts=[conflict.description for conflict in topic.conflicts],
    )


def _summarize_topics(topic_report: ProductTopicReport | None) -> list[TopicSummary]:
    if topic_report is None:
        return []
    return [
        _summarize_topic(topic)
        for topic in topic_report.topics
        if topic.topic not in TOPICS_COVERED_ELSEWHERE and (topic.findings or topic.conflicts)
    ]


async def _require_product(
    db: AgnosticDatabase, product_service: ProductService, slug: str
) -> Product:
    product = await product_service.get_product_by_slug(db, slug)
    if product is None:
        raise ToolError(f"No vendor with slug '{slug}'. Use check_vendors to find the right slug.")
    return product


async def get_vendor_report(db: AgnosticDatabase, slug: str) -> VendorReport:
    product_service = create_product_service()
    product = await _require_product(db, product_service, slug)

    intelligence = await ProductIntelligenceRepository().get_for_overview(db, product_id=product.id)
    if product.thin_evidence or (intelligence is not None and intelligence.thin_evidence):
        raise ToolError(
            f"Clausea found too few policy documents for '{slug}' to produce a reliable report."
        )
    overview = await _load_overview(db, product_service, product, intelligence)
    if overview is None:
        raise ToolError(f"The report for '{slug}' is not available yet.")

    topic_report = await load_product_topic_report(db, product, product_service)
    documents = await product_service.get_product_documents(db, slug)

    return VendorReport(
        slug=product.slug,
        name=overview.product_name,
        company=overview.company_name,
        grade=overview.grade,
        grade_justification=overview.grade_justification,
        verdict=overview.verdict,
        summary=overview.one_line_summary,
        data_collected=overview.data_collected or [],
        third_party_sharing=overview.third_party_sharing,
        concerns=overview.dangers or [],
        protections=overview.benefits or [],
        topics=_summarize_topics(topic_report),
        documents=[
            PolicyDocument(
                document_id=document.id,
                title=document.title,
                doc_type=document.doc_type,
                url=document.url,
                effective_date=_to_date(document.last_updated),
            )
            for document in documents
            if document.doc_type in CORE_DOC_TYPES
        ],
        analyzed_on=_to_date(overview.last_updated),
        report_url=_report_url(product.slug),
    )


def _collect_facts(
    extraction: DocumentExtraction, category: EvidenceCategory | None
) -> list[EvidenceFact]:
    categories = [category] if category else get_args(EvidenceCategory)
    facts = []
    for name in categories:
        value = getattr(extraction, name)
        items = value if isinstance(value, list) else [value] if value else []
        for item in items:
            facts.append(
                EvidenceFact(
                    category=name,
                    details=item.model_dump(exclude={"evidence"}, exclude_none=True),
                    quotes=[
                        Quote(
                            text=span.quote,
                            document_id=span.document_id,
                            document_url=span.url,
                            section=span.section_title,
                            verified=span.verified,
                        )
                        for span in item.evidence
                    ],
                )
            )
    return facts


async def get_evidence(
    db: AgnosticDatabase,
    slug: str,
    document_id: str,
    category: EvidenceCategory | None = None,
    offset: int = 0,
) -> DocumentEvidence:
    product_service = create_product_service()
    product = await _require_product(db, product_service, slug)
    document = await DocumentRepository().find_by_id(db, document_id)
    if (
        document is None
        or not document.is_linked_to_product(product.id)
        or document.doc_type not in CORE_DOC_TYPES
    ):
        raise ToolError(
            f"No document '{document_id}' for '{slug}'. Use a document_id from get_vendor_report."
        )
    if document.extraction is None:
        raise ToolError(f"No evidence has been extracted from document '{document_id}' yet.")

    facts = _collect_facts(document.extraction, category)
    end = offset + MAX_FACTS_PER_PAGE
    return DocumentEvidence(
        document_id=document.id,
        title=document.title,
        doc_type=document.doc_type,
        url=document.url,
        facts=facts[offset:end],
        total_facts=len(facts),
        next_offset=end if end < len(facts) else None,
    )
