"""Fake-only checks for grounded document key points."""

import json
from io import BytesIO

import pymupdf
import pytest
from docx import Document as WordDocument
from sqlalchemy.orm import sessionmaker

from app.models import Document, DocumentPage, DocumentSummary, User
from app.services.study.exports import (
    ExportDocument,
    _markdown_blocks,
    export_docx,
    export_pdf,
)
from app.services.study.key_points import (
    generate_key_points,
    study_sheet_markdown,
    validate_items,
)
from app.services.study.summaries import DocumentSection
from tests.conftest import access_token_for


@pytest.fixture(autouse=True)
def block_t5_weights(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "app.services.study.summaries.T5_WEIGHTS_DIR", tmp_path / "none"
    )


class FakeProvider:
    name = "fake"
    is_external = False

    def __init__(self, answer):
        self.answer = answer
        self.calls = 0

    def generate(self, prompt, system_prompt=None):
        self.calls += 1
        return self.answer


def test_evidence_items_without_exact_source_sentence_are_rejected():
    section = DocumentSection(
        "s",
        "Chapter",
        2,
        2,
        "Alpha is a grounded sentence.",
        [(2, "Alpha is a grounded sentence.")],
    )
    accepted = validate_items(
        [
            {"text": "Grounded", "evidence_sentence": "Alpha is a grounded sentence."},
            {"text": "Invented", "evidence_sentence": "This is not in the document."},
        ],
        section,
    )
    assert accepted == [
        {
            "text": "Grounded",
            "evidence_sentence": "Alpha is a grounded sentence.",
            "page": 2,
        }
    ]


@pytest.mark.parametrize(
    ("length", "budget"),
    [("short", 350), ("standard", 600), ("detailed", 900)],
)
def test_study_sheet_is_grounded_bounded_structured_and_pdf_fits_three_pages(
    db_session, length, budget
):
    user = User(
        email="study-sheet@example.test",
        full_name="Study Sheet",
        password_hash="unused",
    )
    db_session.add(user)
    db_session.flush()
    document = Document(
        owner_id=user.id, title="NLP.pdf", status="ready", is_private=False
    )
    db_session.add(document)
    db_session.flush()
    sentences = [
        f"Attention layer {index} maps query key and value vectors into "
        "contextual representations for the sequence model."
        for index in range(24)
    ]
    sentences.append(
        "Placeholder <num> material must never appear in a generated study sheet."
    )
    source = " ".join(sentences)
    db_session.add(
        DocumentPage(
            document_id=document.id,
            page_number=3,
            text=source,
            cleaned_text=source,
            headings=[{"text": "Attention"}],
        )
    )
    db_session.flush()

    long_text = " ".join(["concise"] * 90)
    answer = {
        "crux": [
            {"text": long_text, "evidence_sentence": sentence}
            for sentence in sentences[:5]
        ],
        "must_know": [
            {"text": long_text, "evidence_sentence": sentence}
            for sentence in sentences[:15]
        ],
        "sections": [
            {
                "title": "Attention",
                "items": [
                    {"text": long_text, "evidence_sentence": sentence}
                    for sentence in sentences[:5]
                ],
            }
        ],
        "formulas": [
            {"text": long_text, "evidence_sentence": sentences[index]}
            for index in range(5, 10)
        ],
        "exam_tips": [
            {"text": long_text, "evidence_sentence": sentences[index]}
            for index in range(10, 15)
        ],
        "self_check": [
            {
                "question": f"What does attention layer {index} do?",
                "answer": long_text,
                "evidence_sentence": sentences[index],
            }
            for index in range(5)
        ],
    }
    answer["must_know"].extend(
        [
            {"text": "Invented", "evidence_sentence": "This is not source evidence."},
            {"text": "<num> placeholder", "evidence_sentence": sentences[15]},
        ]
    )
    provider = FakeProvider(json.dumps(answer))
    result = generate_key_points(db_session, document, "llm", provider, length=length)

    assert provider.calls == 1
    assert result["word_budget"] == budget
    assert result["word_count"] <= result["word_budget"]
    assert {
        "crux",
        "must_know",
        "sections",
        "formulas",
        "exam_tips",
        "self_check",
    }.issubset(result)
    assert len(result["self_check"]) == 5
    assert all(len(item["text"].split()) <= 22 for item in result["must_know"])
    assert "<num>" not in json.dumps(result).casefold()
    all_items = (
        result["crux"]
        + result["must_know"]
        + result["formulas"]
        + result["exam_tips"]
        + [item for section in result["sections"] for item in section["items"]]
    )
    assert all(item["evidence_sentence"] in source for item in all_items)
    assert all(item["page"] == 3 for item in all_items)

    pdf = export_pdf(
        ExportDocument(
            title="Study sheet",
            blocks=_markdown_blocks(study_sheet_markdown(result)),
            study_sheet=True,
        )
    )
    with pymupdf.open(stream=pdf, filetype="pdf") as exported:
        if length in {"standard", "detailed"}:
            assert len(exported) <= 3
        page_fonts = exported.get_page_fonts(0, full=True)
        assert any(
            "Vera" in font[3] and exported.extract_font(font[0])[3]
            for font in page_fonts
        )

    docx = export_docx(
        ExportDocument(
            title="Study sheet",
            blocks=_markdown_blocks(study_sheet_markdown(result)),
            study_sheet=True,
        )
    )
    exported_docx = WordDocument(BytesIO(docx))
    exported_text = "\n".join(paragraph.text for paragraph in exported_docx.paragraphs)
    assert "The crux" in exported_text
    assert "Self-check" in exported_text


def test_provider_failure_falls_back_to_extractive_source_items(db_session):
    user = User(
        email="keypoints@example.test", full_name="Key Points", password_hash="unused"
    )
    db_session.add(user)
    db_session.flush()
    document = Document(
        owner_id=user.id, title="Notes.pdf", status="ready", is_private=False
    )
    db_session.add(document)
    db_session.flush()
    text = "The system stores every valid observation for later analysis. " * 9
    db_session.add(
        DocumentPage(
            document_id=document.id,
            page_number=1,
            text=text,
            cleaned_text=text,
            headings=[],
        )
    )
    db_session.flush()
    provider = FakeProvider("not json")
    result = generate_key_points(db_session, document, "llm", provider)
    assert provider.calls == 1
    assert result["engine_used"] == "extractive"
    assert result["sections"][0]["items"][0]["evidence_sentence"] in text


def test_key_points_cache_is_reused_per_document_and_engine(
    client, db_session, test_engine, monkeypatch
):
    monkeypatch.setattr(
        "app.routers.documents.SessionLocal",
        sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False),
    )
    user = User(
        email="keypoints-cache@example.test", full_name="Cache", password_hash="unused"
    )
    db_session.add(user)
    db_session.flush()
    document = Document(
        owner_id=user.id, title="Cache.pdf", status="ready", is_private=False
    )
    db_session.add(document)
    db_session.flush()
    text = "Caching stores stable generated output for repeated calls. " * 8
    db_session.add(
        DocumentPage(
            document_id=document.id,
            page_number=1,
            text=text,
            cleaned_text=text,
            headings=[],
        )
    )
    db_session.add(
        DocumentSummary(
            document_id=document.id,
            owner_id=user.id,
            summary_type="key_points",
            engine_requested="extractive",
            engine_used="extractive",
            content="Legacy long-form points",
            items=[],
            generation_metadata={"key_points": {"crux": [], "sections": []}},
        )
    )
    db_session.commit()
    headers = {"Authorization": f"Bearer {access_token_for(user.id)}"}
    first = client.post(
        f"/documents/{document.id}/key-points?engine=extractive", headers=headers
    )
    assert first.json()["status"] == "queued"
    completed = client.get(
        f"/documents/{document.id}/key-points?job_id={first.json()['job_id']}",
        headers=headers,
    )
    assert completed.json()["status"] == "complete", completed.json()
    second = client.post(
        f"/documents/{document.id}/key-points?engine=extractive", headers=headers
    )
    assert second.json()["status"] == "complete"
    assert second.json()["result"]["id"] == completed.json()["result"]["id"]
