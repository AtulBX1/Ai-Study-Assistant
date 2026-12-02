# Step 23: Reliable Batch MCQ Generation

## What we built

Quiz generation asks a hosted AI provider for a batch of topic-based,
multiple-choice questions using document chunks only as background context.
Each quiz records and displays which provider generated it.

## Why

Generating one question at a time is slow and can leave a quiz mostly empty.
Batching reduces provider calls. Questions are self-contained so a student can
answer without the document, and private documents are never sent to an API.

## How it works

The backend fetches topic-relevant chunks and closes its database session
before calling the language model. It sends the topic, subject, and difficulty,
then asks for strict JSON with four distinct choices and a valid correct
answer. The server rejects document-dependent phrasing and shuffles choices
before saving them.

One provider call generates the requested batch, followed by at most one
top-up call for missing valid questions. Quiz generation uses Groq first and
Gemini as fallback; a 429 is retried once before switching providers. It never
falls back to local rule-based generation. The API reports requested and
produced counts and records the provider label on the quiz.

## Syllabus concept

This feature combines retrieval-augmented generation with structured NLP
output: retrieved passages provide background while the selected syllabus
topic determines what the question tests.

## Viva questions

1. **Why generate several questions in one provider call?** It reduces latency
   and avoids repeated setup for each question.
2. **Why should a question be self-contained?** A student should be able to
   answer it without needing to read the source document.
3. **What happens when the first response contains too few valid questions?**
   The backend requests only the missing count once.
4. **Why are options shuffled by the server?** It prevents a provider from
   controlling the saved answer position.
5. **How are private documents protected?** Quiz generation is blocked before
   any provider is created or called.
