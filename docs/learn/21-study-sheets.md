# 21. Grounded Study Sheets

## What we built

The summary screen now creates a concise, cited study sheet instead of a long prose summary. Students can select a length and generate from a full document or a matching syllabus unit.

## Why it matters

Revision notes should be short enough to use before an exam and trustworthy enough to study from. Each point keeps the exact source sentence and page so unsupported ideas are rejected.

## How it works

The backend sends a few document sections per request to the configured summary feature provider. It validates each point against source-page text, caches generated sheets by document, length, scope, and engine, and uses an extractive fallback when generation fails. Word budgets are enforced before saving. PDF and DOCX exports use the saved sheet; PDF output is A4 with an embedded font.

## Syllabus connection

This feature applies text summarization and factual grounding: a model selects concise statements, while source evidence limits hallucinations. Page-level citations make the result verifiable.

## Viva questions

1. **Why keep an evidence sentence for every point?**
   It lets the system verify and show the source for each study claim.

2. **How is a page citation assigned?**
   The backend finds the page containing the normalized evidence sentence.

3. **What happens when the provider fails or invents a point?**
   Unsupported points are discarded and the extractive engine supplies grounded sentences.

4. **How is the word limit guaranteed?**
   A final ranking and trimming step checks the selected length's hard word budget before saving.

5. **Why batch several sections in one request?**
   Batching reduces provider calls while keeping source evidence and the requested output structure.
