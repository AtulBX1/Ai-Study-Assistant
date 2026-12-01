# Syllabus Backbone

## What we built

The syllabus is now a nested tree of units and topics. Learners can choose an active syllabus and attach the documents they want to use as notes. Topic mappings and coverage are limited to those notes.

## Why it matters

Units and topics give chat, quizzes, flashcards, study sheets, important questions, and progress one shared scope. When evidence is missing, the app explains that notes must be uploaded instead of inventing facts.

## How it works

The parser recognizes Unit and Module headers, then nests following numbered, bulleted, and comma-separated topics. Background mapping compares note chunks with topic text; manual page mappings can correct it. Features use those mappings to select evidence and store the relevant topic.

Important questions ask the syllabus provider for a six-question batch. Each accepted item must cite an exact sentence and page from mapped notes. If generation is unavailable or ungrounded, local extractive questions use the same evidence.

Progress groups submitted answers by topic. A topic counts toward syllabus progress after at least three answers and 70% accuracy.

## Key syllabus concept

Hierarchical topics make a syllabus useful as a retrieval scope: a unit includes its descendants, while a topic can still be studied on its own.

## Viva questions

1. **Why parse a syllabus into a tree?**
   It keeps units as parents and their topics as children, so scope can include descendants.

2. **How does a chunk become covered by a topic?**
   The mapper compares note-chunk embeddings with topic text, or a learner manually maps pages.

3. **How are important questions grounded?**
   The app accepts evidence only when its quoted sentence and page match a mapped note chunk.

4. **What happens when a topic has no notes?**
   The app says to upload notes covering it and links back to the library.

5. **When does a topic count as syllabus progress?**
   After at least three submitted answers and an accuracy of 70% or higher.
