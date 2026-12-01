# Step 20: Reliable AI Quizzes and Flashcards

## What we built

Quiz generation now asks providers for JSON, reads only the generated message
content, removes code fences, and validates every item before saving it. The
automatic engine tries AI for public documents first and uses offline questions
to fill the remaining type quotas. The quiz screen shows per-type results,
plain-language reasons, and a retry action for server errors.
When the provider fails, including a rate-limit cooldown, even an AI-only quiz
uses the offline generator and reports the provider's exact safe error message.

Flashcards now use their own feature provider and cooldown, or the configured
global provider chain when no flashcard provider is selected. Generation is
independent of quizzes and combines glossary, cloze, and grounded AI cards. New
decks request 30 cards by default; each saved card includes its page and source
evidence, and the review screen shows both.

## Why

Structured output prevents malformed provider responses from silently becoming
empty study material. Feature-specific provider state prevents one feature's
rate limit from unnecessarily blocking another feature. Page evidence helps
students check that a card or answer came from their document.

## How it works

Quiz output is requested with a JSON schema, parsed from `message.content`,
validated with the quiz model, and retried once when its structure is invalid.
Accepted AI questions retain their chunk and page citations. Automatic mode
then uses the offline generator to fill any unfilled question-type quota.
For explicit AI requests, a recorded provider failure or its active rate-limit
cooldown also triggers offline generation; the response and quiz screen retain
the provider reason so the fallback is visible.

Flashcard generation requests structured cards directly from document chunks,
checks that the evidence is an exact sentence on the cited page, and avoids
duplicates. The due list and review endpoint update the spaced-repetition
schedule for Again, Hard, Good, and Easy ratings.

## Syllabus concept

Structured generation is an NLP application pattern: a language model proposes
content, while schema checks and document evidence validate it before use.

## Viva questions

1. **Why parse only `message.content`?** Provider metadata is not generated
   study text and must not be mistaken for an answer.
2. **Why validate AI questions after JSON parsing?** Valid JSON can still have
   missing fields, invalid options, or unsupported answer types.
3. **What happens when an AI provider fails?** The offline engine fills the
   quiz, and the response surfaces the provider reason and fallback.
4. **Why do flashcards have a separate provider chain?** Rate limits and
   cooldowns for flashcards should not block quiz or chat generation.
5. **Why save page evidence with a flashcard?** It lets a learner verify the
   answer against the original document.
