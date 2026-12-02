"""Generated study content must never expose preprocessing-only number masks."""

import json
from collections.abc import Iterator
from typing import Any

from app.models import Document, DocumentPage, User
from app.nlp.preprocessing import normalize_text
from app.services.chunking import rebuild_document_chunks
from tests.conftest import access_token_for


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def test_original_numbers_survive_chunks_and_generated_study_items(
    client, db_session, monkeypatch
) -> None:
    user = User(
        email="number-fidelity@example.test",
        full_name="Number Fidelity",
        password_hash="unused",
    )
    db_session.add(user)
    db_session.flush()
    document = Document(owner_id=user.id, title="NLP notes", status="ready")
    db_session.add(document)
    db_session.flush()
    text = (
        "Transformer models use 42 dimensions for each embedding representation. "
        "Attention weights describe token relationships across a complete input "
        "sequence. Positional encodings provide order information before the "
        "transformer computes contextual vector representations. The encoder "
        "combines self attention with feed forward layers to produce contextual "
        "representations. Those representations support language understanding "
        "and downstream classification tasks."
    )
    page = DocumentPage(
        document_id=document.id,
        page_number=1,
        text=text,
        cleaned_text=normalize_text(text),
        headings=[],
    )
    db_session.add(page)
    db_session.flush()
    chunks = rebuild_document_chunks(db_session, document.id)
    db_session.commit()

    assert chunks
    assert all("<num>" not in chunk.text.lower() for chunk in chunks)
    assert "42 dimensions" in " ".join(chunk.text for chunk in chunks)

    headers = {"Authorization": f"Bearer {access_token_for(user.id)}"}
    summary = client.post(
        f"/study/documents/{document.id}/summaries",
        headers=headers,
        json={"summary_type": "short", "engine": "extractive"},
    )
    assert summary.status_code == 201, summary.text
    assert "<num>" not in " ".join(_strings(summary.json())).lower()
    assert "42" in summary.json()["content"]

    monkeypatch.setattr(
        "app.services.study.flashcards.is_short_noun_phrase", lambda _value: True
    )
    monkeypatch.setattr(
        "app.services.study.flashcards.has_symbols_or_clutter", lambda _value: False
    )

    class FakeProvider:
        name = "fake"

        def generate(self, *_args, **_kwargs):
            return json.dumps(
                [
                    {
                        "question": "What does the <num> model process?",
                        "answer": "attention",
                        "evidence": (
                            "Attention weights describe token relationships across "
                            "a complete input sequence."
                        ),
                    }
                ]
            )

    monkeypatch.setattr(
        "app.services.feature_ai.feature_provider",
        lambda *_args, **_kwargs: FakeProvider(),
    )
    cards = client.post(
        f"/study/documents/{document.id}/flashcards/generate",
        headers=headers,
        params={"count": 1},
    )
    assert cards.status_code == 201, cards.text
    assert cards.json()["created"] == 1
    assert "<num>" not in " ".join(_strings(cards.json())).lower()
