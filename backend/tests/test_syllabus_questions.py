import json
from types import SimpleNamespace

from app.services.syllabus.questions import important_questions


def test_question_batch_uses_only_mapped_note_evidence():
    topic = SimpleNamespace(id=9021, title="Routing")
    mapping = SimpleNamespace(page_start=4, page_end=None)
    chunk = SimpleNamespace(
        id=9021,
        page_start=3,
        page=3,
        section="Routing",
        text=(
            "Routing tables store destination paths for forwarding packets. "
            "Routers update these paths when network links change."
        ),
    )
    result = important_questions(topic, [(mapping, chunk)])
    assert result["status"] == "grounded"
    assert [item["type"] for item in result["items"]] == ["short"] * 3 + [
        "long"
    ] * 2 + ["application"]
    assert all(item["evidence_quote"] in chunk.text for item in result["items"])
    assert all(item["label"] == "From your notes (p.4)" for item in result["items"])
    assert important_questions(topic, [(mapping, chunk)])["cached"] is True


def test_missing_notes_give_clear_next_step():
    topic = SimpleNamespace(id=9022, title="Cryptography")
    assert important_questions(topic, []) == {
        "topic_id": 9022,
        "topic": "Cryptography",
        "status": "no_notes",
        "message": "No notes for this topic: upload notes covering it",
        "items": [],
    }
    assert important_questions(topic, [], suggest_likely=True)["items"] == []


def test_provider_batch_requires_exact_note_evidence_and_falls_back():
    topic = SimpleNamespace(id=9023, title="Routing")
    mapping = SimpleNamespace(page_start=4, page_end=None)
    sentence = "Routing tables store destination paths for forwarding packets."
    chunk = SimpleNamespace(
        id=9023, page_start=3, page=3, section="Routing", text=sentence
    )
    items = [
        {
            "type": kind,
            "question": f"Explain routing evidence item number {index}?",
            "evidence_quote": sentence,
            "page": 4,
        }
        for index, kind in enumerate(
            ["short", "short", "short", "long", "long", "application"]
        )
    ]

    class FakeProvider:
        name = "fake"

        def __init__(self, value):
            self.value = value
            self.calls = 0

        def generate(self, _prompt):
            self.calls += 1
            return json.dumps({"items": self.value})

    provider = FakeProvider(items)
    result = important_questions(topic, [(mapping, chunk)], provider=provider)
    assert provider.calls == 1
    assert [item["type"] for item in result["items"]] == [
        "short",
        "short",
        "short",
        "long",
        "long",
        "application",
    ]
    assert all(item["model_answer_outline"] == [sentence] for item in result["items"])

    ungrounded = FakeProvider([{**items[0], "evidence_quote": "Invented <num> fact."}])
    fallback = important_questions(
        SimpleNamespace(id=9024, title="Routing"),
        [(mapping, chunk)],
        provider=ungrounded,
    )
    assert fallback["generation"] == "local extractive"
    assert len(fallback["items"]) == 6
    assert all("<num>" not in item["question"] for item in fallback["items"])
