"""Loads a product's topic report, building it from the stored rollup on a cache miss."""

from __future__ import annotations

from motor.core import AgnosticDatabase

from src.core.logging import get_logger
from src.models.product import Product
from src.models.topic_report import ProductTopicReport
from src.repositories.document_repository import DocumentRepository
from src.repositories.product_intelligence_repository import ProductIntelligenceRepository
from src.services.product_service import ProductService
from src.services.rollup_hydration import rollup_to_hydrated
from src.services.topic_report_service import build_product_topic_report

logger = get_logger(__name__)


async def load_product_topic_report(
    db: AgnosticDatabase, product: Product, product_service: ProductService
) -> ProductTopicReport | None:
    """Return the topic report, or None when the product has no rollup yet."""
    intelligence_repository = ProductIntelligenceRepository()
    cached_report = await intelligence_repository.get_topic_report_cached(db, product.id)
    if cached_report is not None:
        return cached_report

    intelligence = await intelligence_repository.get_rollup_for_topics(db, product.id)
    if not intelligence or not intelligence.rollup:
        return None

    rollup = intelligence.rollup
    referenced_ids = {document_id for item in rollup.items for document_id in item.document_ids}
    referenced_ids |= {
        document_id for conflict in rollup.conflicts for document_id in conflict.document_ids
    }
    documents_for_hydration = await DocumentRepository().find_by_ids_with_extraction(
        db, product.id, sorted(referenced_ids)
    )
    report = build_product_topic_report(
        product_slug=product.slug,
        rollup=rollup_to_hydrated(
            product_id=product.id,
            product_slug=product.slug,
            rollup=rollup,
            documents=documents_for_hydration,
        ),
        documents=await product_service.get_product_documents(db, product.slug),
    )

    try:
        await intelligence_repository.store_topic_report(db, product.id, report)
    except Exception as exc:
        logger.warning("Failed to store cached topic report for %s: %s", product.id, exc)

    return report
