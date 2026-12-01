"""Private syllabus parsing, mapping, and coverage services."""

import logging
import re
from collections import defaultdict
from collections.abc import Sequence

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import Chunk, ChunkTopic, Document, Syllabus, SyllabusTopic
from app.services.embeddings import get_embedding_service

logger = logging.getLogger(__name__)


def parse_syllabus(text: str) -> list[dict]:
    """Parse unit/module headers and following topic lines into a tree."""
    roots: list[dict] = []
    current_unit: dict | None = None
    last_at_depth: dict[int, dict] = {}
    header = re.compile(r"^\s*(unit\s+[ivxlcdm]+|module\s+\d+)\s*[:.)-]?\s*(.*)$", re.I)
    prefix = re.compile(r"^\s*((?:\d+(?:\.\d+)*[.)]?|[-*•▪◦]))\s*(.*)$")

    def make_node(title: str, order: int) -> dict:
        return {
            "title": title,
            "order": order,
            "keywords": [],
            "sub_topics": [],
            "children": [],
        }

    for raw in text.splitlines():
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip(" \t"))
        line = raw.strip()
        match = header.match(line)
        if match:
            marker, title = match.groups()
            unit_title = (
                f"{marker.strip()}: {title.strip()}"
                if title.strip()
                else marker.strip()
            )
            unit = make_node(unit_title, len(roots))
            roots.append(unit)
            current_unit = unit
            last_at_depth = {0: unit}
            continue
        content = prefix.match(line)
        depth = 1
        if content:
            marker, line = content.groups()
            number_depth = len(re.findall(r"\d+", marker))
            depth = number_depth or max(1, indent // 2 + 1)
            if not number_depth and indent:
                depth = max(depth, max(last_at_depth, default=0) + 1)
        parts = [
            part.strip(" .;:") for part in re.split(r"[,;]", line) if part.strip(" .;:")
        ]
        if not parts:
            continue
        if current_unit is None:
            current_unit = make_node(parts.pop(0), len(roots))
            roots.append(current_unit)
            last_at_depth = {0: current_unit}
            if not parts:
                continue
        for part_index, part in enumerate(parts):
            parent = last_at_depth.get(depth - 1, current_unit)
            child = make_node(part, len(parent["children"]))
            parent["children"].append(child)
            if part_index == 0:
                last_at_depth[depth] = child
            for deeper in [key for key in last_at_depth if key > depth]:
                del last_at_depth[deeper]
    return roots


def flatten_tree(tree: Sequence[dict], parent_id: int | None = None):
    for node in tree:
        yield node, parent_id
        yield from flatten_tree(node.get("children", []), node.get("_id"))


def save_tree(db: Session, syllabus: Syllabus, tree: list[dict]) -> None:
    db.execute(delete(SyllabusTopic).where(SyllabusTopic.syllabus_id == syllabus.id))

    def add(nodes: list[dict], parent: int | None = None):
        for order, node in enumerate(nodes):
            topic = SyllabusTopic(
                syllabus_id=syllabus.id,
                parent_id=parent,
                title=node["title"][:255],
                order=node.get("order", order),
                keywords=node.get("keywords", []),
                sub_topics=node.get("sub_topics", []),
            )
            db.add(topic)
            db.flush()
            add(node.get("children", []), topic.id)

    add(tree)


def descendant_topic_ids(
    db: Session, syllabus_id: int, topic_ids: Sequence[int]
) -> list[int]:
    topics = list(
        db.scalars(
            select(SyllabusTopic).where(SyllabusTopic.syllabus_id == syllabus_id)
        )
    )
    children: dict[int | None, list[int]] = {}
    for topic in topics:
        children.setdefault(topic.parent_id, []).append(topic.id)
    found: list[int] = []
    seen: set[int] = set()

    def visit(topic_id: int) -> None:
        if topic_id in seen:
            return
        seen.add(topic_id)
        found.append(topic_id)
        for child_id in children.get(topic_id, []):
            visit(child_id)

    for topic_id in topic_ids:
        visit(topic_id)
    return found


def syllabus_note_document_ids(syllabus: Syllabus) -> list[int]:
    sources = syllabus.web_sources or {}
    ids = sources.get("note_document_ids")
    if isinstance(ids, list):
        return [value for value in ids if isinstance(value, int)]
    return [
        item["document_id"]
        for item in sources.get("your_notes", [])
        if isinstance(item, dict) and isinstance(item.get("document_id"), int)
    ]


def remap_syllabus(
    db: Session,
    syllabus: Syllabus,
    owner_id: int,
    embedder,
    threshold: float = 0.35,
    document_ids: Sequence[int] | None = None,
) -> int:
    """Map attached ready-note chunks to their best one or two syllabus topics."""
    selected_documents = (
        list(document_ids)
        if document_ids is not None
        else syllabus_note_document_ids(syllabus)
    )
    topics = list(
        db.scalars(
            select(SyllabusTopic).where(SyllabusTopic.syllabus_id == syllabus.id)
        )
    )
    topic_ids = [topic.id for topic in topics]
    if topic_ids:
        db.execute(
            delete(ChunkTopic).where(
                ChunkTopic.topic_id.in_(topic_ids), ChunkTopic.source == "auto"
            )
        )
    if not topics or not selected_documents:
        db.flush()
        return 0
    chunks = list(
        db.scalars(
            select(Chunk)
            .join(Document, Chunk.doc_id == Document.id)
            .where(
                Document.owner_id == owner_id,
                Document.status == "ready",
                Document.id.in_(selected_documents),
            )
        )
    )
    if not chunks:
        db.flush()
        return 0
    topic_text = [
        " ".join([topic.title, *topic.keywords, *topic.sub_topics]) for topic in topics
    ]
    existing = db.execute(
        select(ChunkTopic.chunk_id, ChunkTopic.topic_id, ChunkTopic.source).where(
            ChunkTopic.chunk_id.in_([chunk.id for chunk in chunks]),
            ChunkTopic.topic_id.in_(topic_ids),
        )
    )
    manual_by_chunk: dict[int, set[int]] = {}
    for chunk_id, topic_id, source in existing:
        if source == "manual":
            manual_by_chunk.setdefault(chunk_id, set()).add(topic_id)
    vectors = np.asarray(
        embedder.embed_texts([chunk.text for chunk in chunks] + topic_text), dtype=float
    )
    chunk_vectors, topic_vectors = vectors[: len(chunks)], vectors[len(chunks) :]
    matrix = chunk_vectors @ topic_vectors.T
    added = 0
    for chunk, scores in zip(chunks, matrix, strict=True):
        manual = manual_by_chunk.get(chunk.id, set())
        if manual:
            continue
        candidates = sorted(enumerate(scores), key=lambda pair: pair[1], reverse=True)
        selected = 0
        for index, score in candidates:
            topic = topics[index]
            if topic.id in manual or score < threshold:
                continue
            db.add(
                ChunkTopic(
                    chunk_id=chunk.id,
                    topic_id=topic.id,
                    score=float(score),
                    source="auto",
                )
            )
            added += 1
            selected += 1
            if selected >= 2:
                break
    db.flush()
    return added


def remap_syllabus_background(syllabus_id: int, owner_id: int) -> None:
    """Best-effort remap using an isolated session after syllabus/document updates."""
    try:
        with SessionLocal() as db:
            syllabus = db.scalar(
                select(Syllabus).where(
                    Syllabus.id == syllabus_id, Syllabus.owner_id == owner_id
                )
            )
            if syllabus is None:
                return
            remap_syllabus(
                db,
                syllabus,
                owner_id,
                get_embedding_service(),
                get_settings().syllabus_mapping_threshold,
            )
            db.commit()
    except Exception:
        logger.exception(
            "Best-effort syllabus mapping failed for syllabus %s", syllabus_id
        )


def coverage(db: Session, syllabus_id: int) -> dict:
    syllabus = db.get(Syllabus, syllabus_id)
    selected_documents = syllabus_note_document_ids(syllabus) if syllabus else []
    topics = list(
        db.scalars(
            select(SyllabusTopic)
            .where(SyllabusTopic.syllabus_id == syllabus_id)
            .order_by(SyllabusTopic.order)
        )
    )
    descendants: dict[int, list[int]] = {
        topic.id: descendant_topic_ids(db, syllabus_id, [topic.id]) for topic in topics
    }
    all_mappings = list(
        db.execute(
            select(ChunkTopic, Chunk)
            .join(Chunk, ChunkTopic.chunk_id == Chunk.id)
            .where(
                ChunkTopic.topic_id.in_([topic.id for topic in topics]),
                Chunk.doc_id.in_(selected_documents) if selected_documents else False,
            )
        )
    )
    by_topic: dict[int, list[tuple[ChunkTopic, Chunk]]] = defaultdict(list)
    for mapping, chunk in all_mappings:
        by_topic[mapping.topic_id].append((mapping, chunk))
    result = []
    for topic in topics:
        rows = [
            row
            for descendant_id in descendants[topic.id]
            for row in by_topic.get(descendant_id, [])
        ]
        chunks = {chunk.id: chunk for _, chunk in rows}
        pages = sorted(
            {
                page
                for mapping, chunk in rows
                for page in range(
                    mapping.page_start or chunk.page_start,
                    (mapping.page_end or chunk.page_end) + 1,
                )
            }
        )
        pages_by_document: dict[int, set[int]] = defaultdict(set)
        for mapping, chunk in rows:
            pages_by_document[chunk.doc_id].update(
                range(
                    mapping.page_start or chunk.page_start,
                    (mapping.page_end or chunk.page_end) + 1,
                )
            )
        documents = sorted(pages_by_document)
        status = "no notes" if not chunks else "thin" if len(chunks) < 3 else "covered"
        result.append(
            {
                "topic_id": topic.id,
                "title": topic.title,
                "parent_id": topic.parent_id,
                "chunks": len(chunks),
                "pages": pages,
                "documents": documents,
                "pages_by_document": [
                    {"document_id": document_id, "pages": sorted(document_pages)}
                    for document_id, document_pages in sorted(pages_by_document.items())
                ],
                "status": status,
            }
        )
    covered = sum(item["status"] == "covered" for item in result)
    coverage_points = sum(
        1 if item["status"] == "covered" else 0.5 if item["status"] == "thin" else 0
        for item in result
    )
    return {
        "topics": result,
        "units": [item for item in result if item["parent_id"] is None],
        "percent": round(coverage_points / len(result) * 100, 2) if result else 0.0,
        "covered_topics": covered,
        "total_topics": len(result),
    }
