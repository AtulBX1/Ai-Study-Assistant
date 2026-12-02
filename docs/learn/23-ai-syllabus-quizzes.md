# AI syllabus parsing and unit quizzes

## What we built

The syllabus page can upload a PDF, show its course title and units, edit an
incorrectly parsed unit, and create a ten-question quiz from any unit.

## Why

Units are the main sections of a course. Keeping their subtopics inside each
unit makes the syllabus easier to review and gives each quiz a clear scope.

## How it works

The backend reads PDF text on the computer first. A text-only PDF is sent to
Groq, with Gemini as a backup, to return an ordered JSON list. The server
checks unit titles against the PDF before saving them. A private upload is
rejected before any AI provider is called. Quiz requests pass the unit title
and its topics to the existing quiz generator and open the saved quiz in the
quiz pages.

## Syllabus concept

PDF text extraction turns document pages into text that a language model can
organize. The model's output still needs validation: checking titles against
the original text helps remove unsupported units.

## Viva questions

1. **Why extract PDF text locally?**  
   It avoids sending the PDF itself to an AI service and lets us detect
   scanned PDFs before generation.
2. **Why ask for strict JSON?**  
   Structured output can be validated and saved in the right database fields.
3. **What does the title check prevent?**  
   It rejects a unit name that the model invented and that is not supported by
   the extracted PDF text.
4. **Why keep topics inside a unit?**  
   Topics are sub-points, while the top-level unit is the course section to
   quiz.
5. **How does a unit quiz use the existing quiz module?**  
   It passes the unit title and topic text into the existing MCQ generator,
   then saves and opens the generated quiz using the existing quiz pages.
