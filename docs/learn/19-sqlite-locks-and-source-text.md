# SQLite Locks and Source Text

## What we built

SQLite now uses WAL mode, normal synchronous writes, and a 15-second busy timeout
for every connection. Local background jobs share one writer. Model and LLM work
starts after the database session has released its connection. Page and chunk
content stays as extracted from the source; number masks are reserved for
preprocessing and are removed from generated study items.

## Why it matters

WAL lets readers keep working while a writer saves data. A busy timeout gives a
short competing write time to finish instead of failing immediately. Short
transactions reduce the time that SQLite is locked. Keeping the original text
also protects numbers and citations from being replaced by preprocessing markers.

## How it works

SQLAlchemy configures SQLite PRAGMAs whenever it opens a connection. Local
background jobs run serially, and services close their sessions before embedding,
retrieval, or generation work. Summary generation reads the original page text;
quiz and flashcard persistence strips any remaining `<num>` marker. Tests check
the PRAGMAs, concurrent writers, and generated text.

## Syllabus concept

This step connects reliable database transactions with safe NLP preprocessing:
store source evidence faithfully, and keep transformed text in the index rather
than replacing the text students need to cite.

## Viva questions

1. **What does WAL mean?** Write-Ahead Logging; SQLite records changes in a log
   so readers and a writer can work with fewer conflicts.
2. **Why set a busy timeout?** It lets a connection wait briefly for a competing
   write instead of failing at the first lock.
3. **Why keep transactions short?** Short transactions hold database locks for
   less time.
4. **Why should a session be released before an LLM call?** Generation can take
   time, and an open transaction can unnecessarily retain a database connection.
5. **Why must chunk text preserve original numbers?** It is evidence for answers
   and citations; masked values are preprocessing artifacts, not source content.
