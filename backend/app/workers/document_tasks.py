"""Background tasks for PDF document ingestion."""

import logging

from sqlalchemy import select

from app.celery_app import celery_app
from app.core.database import SessionLocal
from app.models import Document, Syllabus
from app.services.document_ingestion import ingest_document
from app.services.file_storage import create_file_storage
from app.services.syllabus import remap_syllabus_background, syllabus_note_document_ids

logger = logging.getLogger(__name__)


@celery_app.task(name="ingest_document")
def process_document_job(document_id: int) -> None:
    """Open worker resources and run ingestion for one document."""
    storage = create_file_storage()
    with SessionLocal() as db:
        try:
            ingest_document(document_id, db, storage)
            document = db.get(Document, document_id)
            if document and document.status == "ready":
                syllabi = list(
                    db.scalars(
                        select(Syllabus).where(Syllabus.owner_id == document.owner_id)
                    )
                )
                for syllabus in syllabi:
                    if document.id in syllabus_note_document_ids(syllabus):
                        remap_syllabus_background(syllabus.id, document.owner_id)
        except Exception:
            logger.exception("Document ingestion failed for document %s", document_id)
            raise
