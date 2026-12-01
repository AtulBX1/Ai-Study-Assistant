"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { getDocumentPage, listDocuments, type DocumentRecord } from "@/lib/documents";
import {
  addTopic,
  bindSyllabusNotes,
  createSyllabus,
  deleteTopic,
  editTopic,
  getCoverage,
  getImportantQuestions,
  getSyllabus,
  listSyllabi,
  previewSyllabus,
  setActiveSyllabus,
  type Coverage,
  type ImportantQuestion,
  type SyllabusNode,
  type SyllabusSummary,
} from "@/lib/syllabus";

function flatten(nodes: SyllabusNode[]): SyllabusNode[] {
  return nodes.flatMap((node) => [node, ...flatten(node.children ?? [])]);
}

function editAt(
  nodes: SyllabusNode[],
  path: number[],
  update: (node: SyllabusNode) => SyllabusNode,
): SyllabusNode[] {
  return nodes.map((node, index) => {
    if (path[0] !== index) return node;
    if (path.length === 1) return update(node);
    return { ...node, children: editAt(node.children ?? [], path.slice(1), update) };
  });
}

function removeAt(nodes: SyllabusNode[], path: number[]): SyllabusNode[] {
  if (path.length === 1) return nodes.filter((_, index) => index !== path[0]);
  return nodes.map((node, index) =>
    index === path[0]
      ? { ...node, children: removeAt(node.children ?? [], path.slice(1)) }
      : node,
  );
}

function moveAt(nodes: SyllabusNode[], path: number[], direction: -1 | 1): SyllabusNode[] {
  if (path.length === 1) {
    const target = path[0] + direction;
    if (target < 0 || target >= nodes.length) return nodes;
    const next = [...nodes];
    [next[path[0]], next[target]] = [next[target], next[path[0]]];
    return next.map((node, order) => ({ ...node, order }));
  }
  return nodes.map((node, index) =>
    index === path[0]
      ? { ...node, children: moveAt(node.children ?? [], path.slice(1), direction) }
      : node,
  );
}

function TopicEditor({
  nodes,
  path = [],
  onChange,
}: {
  nodes: SyllabusNode[];
  path?: number[];
  onChange: (tree: SyllabusNode[]) => void;
}) {
  return (
    <ul className="space-y-2">
      {nodes.map((node, index) => {
        const nodePath = [...path, index];
        return (
          <li key={node.id ?? `${nodePath.join(".")}-${node.title}`} className="space-y-2">
            <div className="flex flex-wrap items-center gap-2" style={{ marginLeft: `${path.length * 20}px` }}>
              <input
                aria-label={`Topic ${node.title}`}
                className="min-w-40 flex-1 rounded border bg-background p-2"
                value={node.title}
                onChange={(event) =>
                  onChange(editAt(nodes, [index], (item) => ({ ...item, title: event.target.value })))
                }
              />
              <Button type="button" size="sm" variant="outline" onClick={() => onChange(moveAt(nodes, [index], -1))} aria-label={`Move ${node.title} up`}>↑</Button>
              <Button type="button" size="sm" variant="outline" onClick={() => onChange(moveAt(nodes, [index], 1))} aria-label={`Move ${node.title} down`}>↓</Button>
              <Button type="button" size="sm" variant="outline" onClick={() => onChange(removeAt(nodes, [index]))}>Delete</Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => onChange(editAt(nodes, [index], (item) => ({
                  ...item,
                  children: [...(item.children ?? []), { title: "New topic", order: item.children?.length ?? 0, children: [] }],
                })))}
              >
                Add child
              </Button>
            </div>
            {node.children?.length ? (
              <TopicEditor
                nodes={node.children}
                path={nodePath}
                onChange={(children) =>
                  onChange(editAt(nodes, [index], (item) => ({ ...item, children })))
                }
              />
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

export default function SyllabusPage() {
  const [items, setItems] = useState<SyllabusSummary[]>([]);
  const [active, setActive] = useState<number | null>(null);
  const [coverage, setCoverage] = useState<Coverage | null>(null);
  const [docs, setDocs] = useState<DocumentRecord[]>([]);
  const [noteIds, setNoteIds] = useState<number[]>([]);
  const [isCreating, setIsCreating] = useState(true);
  const [title, setTitle] = useState("Course syllabus");
  const [text, setText] = useState("");
  const [tree, setTree] = useState<SyllabusNode[]>([]);
  const [source, setSource] = useState("");
  const [error, setError] = useState("");
  const [useWebSearch, setUseWebSearch] = useState(false);
  const [questionBatches, setQuestionBatches] = useState<Record<number, { status: string; message?: string; items: ImportantQuestion[] }>>({});
  const [questionBusy, setQuestionBusy] = useState<number | null>(null);

  const refresh = useCallback(async (id = active) => {
    const all = await listSyllabi();
    setItems(all);
    if (id) {
      const [cov, detail] = await Promise.all([getCoverage(id), getSyllabus(id)]);
      setCoverage(cov);
      setTree(detail.tree);
      setNoteIds(detail.sources?.your_notes?.flatMap((note) => note.document_id ? [note.document_id] : []) ?? []);
      setActive(id);
    } else {
      setCoverage(null);
      setTree([]);
    }
  }, [active]);

  useEffect(() => {
    void Promise.all([listSyllabi(), listDocuments(0, 100)])
      .then(([all, documents]) => {
        setItems(all);
        setDocs(documents);
        const current = all.find((item) => item.active) ?? all[0];
        setIsCreating(all.length === 0);
        if (current) setActive(current.id);
      })
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Unable to load syllabi."));
  }, []);

  useEffect(() => {
    if (active) void refresh(active).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Unable to load coverage."));
  }, [active, refresh]);

  const topics = flatten(tree);

  async function parse() {
    try {
      setIsCreating(true);
      if (source) {
        const document = docs.find((item) => String(item.id) === source);
        if (!document?.page_count) throw new Error("The selected document has no readable pages yet.");
        const pages = await Promise.all(
          Array.from({ length: document.page_count }, (_, index) => getDocumentPage(document.id, index + 1)),
        );
        const parsedText = pages.map((page) => page.text).join("\n");
        setText(parsedText);
        setTree(await previewSyllabus(parsedText));
      } else {
        setTree(await previewSyllabus(text));
      }
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not parse syllabus.");
    }
  }

  async function save() {
    try {
      const result = await createSyllabus({
        title,
        ...(source ? { document_id: Number(source) } : { text }),
        note_document_ids: noteIds,
        use_web_search: useWebSearch,
      });
      const oldNodes = flatten(result.tree);
      const retained = new Set<number>();
      const sync = async (nodes: SyllabusNode[], parents: SyllabusNode[], parentId?: number) => {
        for (let index = 0; index < nodes.length; index += 1) {
          const node = nodes[index];
          const existing = parents[index];
          let id = existing?.id;
          if (id) {
            retained.add(id);
            await editTopic(result.id, id, { title: node.title, order: index, parent_id: parentId ?? null });
          } else {
            const created = await addTopic(result.id, node.title, index, parentId) as { id?: number };
            id = created.id;
            if (!id) throw new Error("Could not save a syllabus topic.");
          }
          await sync(node.children ?? [], existing?.children ?? [], id);
        }
      };
      await sync(tree, result.tree);
      for (const old of oldNodes.reverse()) {
        if (old.id && !retained.has(old.id)) await deleteTopic(result.id, old.id);
      }
      await bindSyllabusNotes(result.id, noteIds);
      await setActiveSyllabus(result.id);
      setError("");
      setActive(result.id);
      setIsCreating(false);
      setText("");
      setSource("");
      await refresh(result.id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save syllabus.");
    }
  }

  async function chooseSyllabus(value: string) {
    const id = Number(value) || null;
    try {
      await setActiveSyllabus(id);
      setActive(id);
      setIsCreating(false);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not set the active syllabus.");
    }
  }

  async function saveNotes() {
    if (!active) return;
    try {
      await bindSyllabusNotes(active, noteIds);
      await refresh(active);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save note selection.");
    }
  }

  async function loadQuestions(topicId: number) {
    if (!active) return;
    setQuestionBusy(topicId);
    try {
      const batch = await getImportantQuestions(active, topicId);
      setQuestionBatches((old) => ({ ...old, [topicId]: batch }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not generate questions.");
    } finally {
      setQuestionBusy(null);
    }
  }

  async function runTopicAction(action: () => Promise<unknown>) {
    try {
      await action();
      if (active) await refresh(active);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not update the topic.");
    }
  }

  return (
    <main className="mx-auto w-full max-w-6xl space-y-6 px-4 py-8">
      <PageHeader title="Syllabus" description="Make your syllabus the scope for notes, practice and progress." />
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}

      <Card>
        <CardContent className="space-y-4 p-5">
          <h2 className="font-semibold">Create a syllabus</h2>
          {items.length > 0 && !isCreating && <Button variant="outline" onClick={() => { setTree([]); setText(""); setSource(""); setIsCreating(true); }}>Create another syllabus</Button>}
          <input aria-label="Syllabus title" className="w-full rounded border bg-background p-2" value={title} onChange={(event) => setTitle(event.target.value)} />
          <textarea aria-label="Paste syllabus" className="min-h-28 w-full rounded border bg-background p-2" placeholder={"Unit I: Text processing\nTokenization, stemming; TF-IDF"} value={text} onChange={(event) => setText(event.target.value)} />
          <label className="block text-sm">Parse from a document
            <select aria-label="Syllabus document" value={source} onChange={(event) => setSource(event.target.value)} className="ml-2 rounded border bg-background p-2">
              <option value="">Paste text</option>
              {docs.filter((document) => document.status === "ready").map((document) => <option key={document.id} value={document.id}>{document.title}</option>)}
            </select>
          </label>
          <fieldset className="space-y-1">
            <legend className="text-sm font-medium">Choose notes to bind</legend>
            {docs.length ? docs.map((document) => (
              <label key={document.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={noteIds.includes(document.id)} onChange={(event) => setNoteIds((current) => event.target.checked ? [...current, document.id] : current.filter((id) => id !== document.id))} />
                {document.title} <span className="text-muted-foreground">({document.status})</span>
              </label>
            )) : <p className="text-sm">No documents yet. <Link className="underline" href="/library">Upload notes in your library</Link>.</p>}
          </fieldset>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={useWebSearch} disabled={!source || docs.find((document) => String(document.id) === source)?.is_private !== false} onChange={(event) => setUseWebSearch(event.target.checked)} />Use supplementary web sources</label>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => void parse()}>Preview topics</Button>
            {tree.length > 0 && <Button onClick={() => void save()}>Save and activate</Button>}
          </div>
          {isCreating && tree.length > 0 && (
            <section aria-label="Syllabus preview" className="space-y-3">
              <h3 className="font-medium">Edit the topic tree</h3>
              <TopicEditor nodes={tree} onChange={setTree} />
              <Button variant="outline" onClick={() => setTree((old) => [...old, { title: "New unit or topic", order: old.length, children: [] }])}>Add parent topic</Button>
            </section>
          )}
        </CardContent>
      </Card>

      {items.length > 0 && (
        <section className="space-y-3">
          <label className="block text-sm">Active syllabus
            <select aria-label="Active syllabus" className="ml-2 rounded border bg-background p-2" value={active ?? ""} onChange={(event) => void chooseSyllabus(event.target.value)}>
              <option value="">No active syllabus</option>
              {items.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
            </select>
          </label>
          {active && <>
            <fieldset className="rounded border p-3">
              <legend className="px-1 text-sm font-medium">Notes for this syllabus</legend>
              {docs.map((document) => (
                <label key={document.id} className="mr-4 inline-flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={noteIds.includes(document.id)} onChange={(event) => setNoteIds((current) => event.target.checked ? [...current, document.id] : current.filter((id) => id !== document.id))} />
                  {document.title} ({document.status})
                </label>
              ))}
              <Button size="sm" className="mt-2" onClick={() => void saveNotes()}>Save notes and map</Button>
              {!noteIds.length && <p className="mt-2 text-sm">No document source attached. <Link className="underline" href="/library">Upload notes</Link>, then select them here.</p>}
            </fieldset>
            {coverage && <>
              <h2 className="text-xl font-semibold">Syllabus coverage: {coverage.percent}%</h2>
              {topics.map((node, index) => {
                if (!node.id) return null;
                const row = coverage.topics.find((item) => item.topic_id === node.id);
                const depth = (() => {
                  let result = 0;
                  const visit = (nodes: SyllabusNode[], level: number): boolean => {
                    for (const candidate of nodes) {
                      if (candidate.id === node.id) { result = level; return true; }
                      if (visit(candidate.children ?? [], level + 1)) return true;
                    }
                    return false;
                  };
                  visit(tree, 0);
                  return result;
                })();
                const documentId = row?.documents[0];
                const topicLink = `/chat${documentId ? `/${documentId}` : ""}?topicId=${node.id}`;
                const questionBatch = questionBatches[node.id];
                return (
                  <article key={node.id} className="space-y-2 rounded border p-3" style={{ marginLeft: `${depth * 16}px` }}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <strong>{node.title}</strong>
                      <span className="text-sm">{row?.status ?? "no notes"} · {row?.chunks ?? 0} chunks · pages {row?.pages.join(", ") || "—"}</span>
                    </div>
                    <p className="text-sm text-muted-foreground">Documents: {row?.documents.map((id) => docs.find((document) => document.id === id)?.title ?? `Document ${id}`).join(", ") || "—"}</p>
                    <div className="flex flex-wrap gap-2">
                      <Button size="sm" variant="outline" disabled={!documentId} onClick={() => { window.location.href = topicLink; }}>Chat</Button>
                      <Link href={`/quizzes/new?syllabusId=${active}&topicId=${node.id}&title=${encodeURIComponent(node.title)}`}><Button size="sm" variant="outline">Quiz</Button></Link>
                      <Link href={`/flashcards?syllabusId=${active}&topicId=${node.id}`}><Button size="sm" variant="outline">Flashcards</Button></Link>
                      <Link href={`/summary?syllabusId=${active}&topicId=${node.id}`}><Button size="sm" variant="outline">Summary</Button></Link>
                      <Button size="sm" variant="outline" disabled={questionBusy === node.id} onClick={() => void loadQuestions(node.id!)}>Important questions</Button>
                      <Button size="sm" variant="outline" disabled={index === 0} onClick={() => void runTopicAction(() => editTopic(active, node.id!, { order: Math.max(0, index - 1) }))}>↑</Button>
                      <Button size="sm" variant="outline" disabled={index === topics.length - 1} onClick={() => void runTopicAction(() => editTopic(active, node.id!, { order: index + 1 }))}>↓</Button>
                      <Button size="sm" variant="outline" onClick={() => { const name = window.prompt("Rename topic", node.title); if (name?.trim()) void runTopicAction(() => editTopic(active, node.id!, { title: name.trim() })); }}>Rename</Button>
                      <Button size="sm" variant="outline" onClick={() => { const name = window.prompt("New child topic"); if (name?.trim()) void runTopicAction(() => addTopic(active, name.trim(), node.children?.length ?? 0, node.id)); }}>Add child</Button>
                      <Button size="sm" variant="outline" onClick={() => void runTopicAction(() => deleteTopic(active, node.id!))}>Delete</Button>
                    </div>
                    {row?.pages.map((page) => documentId && <Link key={page} className="mr-1 rounded-full border px-2 py-0.5 text-xs underline" href={`/chat/${documentId}?page=${page}`}>p. {page}</Link>)}
                    {questionBatch && <section className="space-y-2 border-t pt-2" aria-label={`Important questions for ${node.title}`}>
                      <p className="font-medium">{questionBatch.message ?? "Important questions from your notes"}</p>
                      {questionBatch.items.map((item) => (
                        <article key={`${item.importance_rank}-${item.question}`} className="space-y-1 text-sm">
                          <p><strong>{item.type}:</strong> {item.question}</p>
                          <p>Answer outline: {item.model_answer_outline.join(" ")}</p>
                          {item.evidence_quote && <details><summary className="cursor-pointer">Source evidence · p. {item.page}</summary><blockquote>{item.evidence_quote}</blockquote>{documentId && item.page && <Link className="inline-block underline" href={`/chat/${documentId}?page=${item.page}`}>Open source page</Link>}</details>}
                          <div className="flex gap-3">
                            <Link className="underline" href={`${topicLink}&query=${encodeURIComponent(item.question)}`}>Practice in chat</Link>
                            <Link className="underline" href={`/flashcards?syllabusId=${active}&topicId=${node.id}`}>Add to flashcards</Link>
                          </div>
                        </article>
                      ))}
                    </section>}
                  </article>
                );
              })}
              <Button variant="outline" onClick={() => { const name = window.prompt("New unit or parent topic"); if (name?.trim()) void runTopicAction(() => addTopic(active, name.trim(), topics.length)); }}>Add parent topic</Button>
            </>}
          </>}
        </section>
      )}
    </main>
  );
}
