# StudyMate demo (5 minutes)

Before the demo, run `./scripts/demo_setup.ps1` in PowerShell. It migrates the local database, seeds `demo-me@demo.invalid` (password `DemoStudy2026!`) with two ready sample documents and the “Demo: AI Study Foundations” syllabus, starts the API, warms local models in the background, builds the frontend for production, and starts it. Allow model files to finish loading before presenting Local-only mode.

| Time | Click path | What to say |
| --- | --- | --- |
| 0:00–0:30 | Open `http://localhost:3000`; sign in with the demo account above. | The account has two prepared documents and an aligned syllabus. |
| 0:30–1:45 | Settings → AI services → enable **Local-only mode**. Open Chat and select “Demo: Retrieval and Search”; ask “Explain hybrid search and cite the source.” | Local retrieval and extractive generation keep the answer grounded in the document. |
| 1:45–2:45 | Settings → AI services → turn Local-only mode off. Return to Chat and ask a follow-up. | When a provider is configured, this uses the selected external LLM; the UI reports the actual provider. Without a key it falls back to local extraction. |
| 2:45–4:00 | In Chat, enable **Web search** and ask for a recent example related to retrieval. | Web results are labeled separately from course notes and include source links. This step needs configured web search. |
| 4:00–5:00 | Open Summary, select “Demo: Language Models”, generate the summary, and expand **Under the hood** once. | The panel shows which engine actually ran and how the answer was checked against the cited page. |

If the readiness banner reports a service problem, check `http://localhost:8000/health/ready`. Local-only mode requires the configured local inference models; web search requires a provider key.
