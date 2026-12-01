"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import {
  listDocuments,
  readKeyPoints,
  requestKeyPoints,
  type KeyPointItem,
  type KeyPointsResult,
} from "@/lib/documents";
import { downloadStudyExport } from "@/lib/quiz-study";
import { getCoverage, getSyllabus, listSyllabi, type SyllabusNode, type SyllabusSummary } from "@/lib/syllabus";

type Length = KeyPointsResult["length"];
type Scope = KeyPointsResult["scope"];

function PageChip({ documentId, page }: { documentId: number; page: number }) {
  return (
    <Link
      className="ml-1 inline-flex rounded-full border border-border px-2 py-0.5 text-xs font-medium text-primary hover:bg-muted"
      href={`/chat/${documentId}?page=${page}`}
      aria-label={`Open source document at page ${page}`}
    >
      p. {page}
    </Link>
  );
}

function Evidence({ sentence }: { sentence: string }) {
  return (
    <details className="mt-1 text-sm text-muted-foreground">
      <summary className="w-fit cursor-pointer">Source evidence</summary>
      <p className="mt-1">{sentence}</p>
    </details>
  );
}

function GroundedPoint({
  item,
  documentId,
}: {
  item: KeyPointItem;
  documentId: number;
}) {
  return (
    <li className="space-y-1">
      <div className="flex flex-wrap items-baseline gap-x-1">
        <ReactMarkdown remarkPlugins={[remarkMath]} rehypePlugins={[rehypeKatex]}>
          {item.text}
        </ReactMarkdown>
        <PageChip documentId={documentId} page={item.page} />
      </div>
      <Evidence sentence={item.evidence_sentence} />
    </li>
  );
}

function copyText(result: KeyPointsResult): string {
  const lines = ["# Study sheet", "", "## The crux"];
  lines.push(...result.crux.map((item) => `- ${item.text} [p. ${item.page}]`));
  lines.push("", "## Must-know points");
  lines.push(...result.must_know.map((item) => `- ${item.text} [p. ${item.page}]`));
  for (const section of result.sections) {
    lines.push("", `## ${section.title}`);
    lines.push(...section.items.map((item) => `- ${item.text} [p. ${item.page}]`));
  }
  lines.push("", "## Formulas and algorithms");
  lines.push(...result.formulas.map((item) => `- ${item.text} [p. ${item.page}]`));
  lines.push("", "## Common mistakes and exam tips");
  lines.push(...result.exam_tips.map((item) => `- ${item.text} [p. ${item.page}]`));
  lines.push("", "## Self-check");
  lines.push(
    ...result.self_check.map(
      (item) => `- ${item.question} Answer: ${item.answer} [p. ${item.page}]`,
    ),
  );
  return lines.join("\n");
}

export default function SummaryPage() {
  const searchParams = useSearchParams();
  const [selected, setSelected] = useState<number | null>(null);
  const [job, setJob] = useState<string | undefined>();
  const [length, setLength] = useState<Length>("standard");
  const [scope, setScope] = useState<Scope>("document");
  const [unit, setUnit] = useState("");
  const [syllabi, setSyllabi] = useState<SyllabusSummary[]>([]);
  const [syllabusId, setSyllabusId] = useState<number | null>(null);
  const [topicId, setTopicId] = useState<number | null>(null);
  const [topicOptions, setTopicOptions] = useState<SyllabusNode[]>([]);
  const [topicPages, setTopicPages] = useState<number[]>([]);
  const [actionError, setActionError] = useState<string | null>(null);
  const docs = useQuery({
    queryKey: ["documents", "summary-picker"],
    queryFn: () => listDocuments(0, 100),
  });
  const options = { length, scope, ...(scope === "unit" ? { unit, ...(topicPages.length ? { pages: topicPages } : {}) } : {}) };
  const points = useQuery({
    queryKey: ["study-sheet", selected, job, length, scope, unit, topicPages],
    queryFn: () => readKeyPoints(selected!, job, options),
    enabled: selected !== null,
    refetchInterval: (query) =>
      query.state.data?.status === "queued" ||
      query.state.data?.status === "running"
        ? 700
        : false,
  });
  const result = points.data?.result;

  useEffect(() => {
    const requestedSyllabus = Number(searchParams.get("syllabusId"));
    const requestedTopic = Number(searchParams.get("topicId"));
    void listSyllabi().then(async (all) => {
      setSyllabi(all);
      const current = all.find((item) => item.id === requestedSyllabus) ?? all.find((item) => item.active);
      if (!current) return;
      setSyllabusId(current.id);
      const [detail, coverage] = await Promise.all([getSyllabus(current.id), getCoverage(current.id)]);
      const flatten = (nodes: SyllabusNode[]): SyllabusNode[] => nodes.flatMap((node) => [node, ...flatten(node.children ?? [])]);
      const topics = flatten(detail.tree);
      setTopicOptions(topics);
      const topic = topics.find((item) => item.id === requestedTopic);
      if (!topic?.id) return;
      setTopicId(topic.id);
      setUnit(topic.title);
      setScope("unit");
      const row = coverage.topics.find((item) => item.topic_id === topic.id);
      const sourceDocumentId = row?.documents[0];
      setTopicPages(
        row?.pages_by_document?.find((item) => item.document_id === sourceDocumentId)?.pages ??
          row?.pages ??
          [],
      );
      if (sourceDocumentId) setSelected(sourceDocumentId);
    }).catch((error: unknown) => setActionError(error instanceof Error ? error.message : "Could not load syllabus topics."));
  }, [searchParams]);

  const start = async (regenerate = false) => {
    if (selected === null) return;
    setActionError(null);
    try {
      const response = await requestKeyPoints(selected, options, regenerate);
      setJob(response.job_id);
      if (response.status === "complete") {
        await points.refetch();
      } else {
        await points.refetch();
      }
    } catch (error) {
      setActionError(
        error instanceof Error ? error.message : "Study sheet generation failed.",
      );
    }
  };

  const exportResult = async (format: "pdf" | "docx") => {
    if (!result?.id) return;
    setActionError(null);
    try {
      const blob = await downloadStudyExport("summary", result.id, format);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `study-sheet.${format}`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      setActionError(
        error instanceof Error ? error.message : `Could not export ${format.toUpperCase()}.`,
      );
    }
  };

  const copyResult = async () => {
    if (!result) return;
    try {
      await navigator.clipboard.writeText(copyText(result));
      setActionError(null);
    } catch (error) {
      setActionError(
        error instanceof Error ? error.message : "Could not copy the study sheet.",
      );
    }
  };

  const chooseSyllabus = async (id: number) => {
    setSyllabusId(id || null);
    setTopicId(null);
    setTopicPages([]);
    if (!id) {
      setTopicOptions([]);
      return;
    }
    try {
      const detail = await getSyllabus(id);
      const flatten = (nodes: SyllabusNode[]): SyllabusNode[] =>
        nodes.flatMap((node) => [node, ...flatten(node.children ?? [])]);
      setTopicOptions(flatten(detail.tree));
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not load syllabus topics.");
    }
  };

  const chooseTopic = async (id: number) => {
    setTopicId(id || null);
    setJob(undefined);
    if (!id || !syllabusId) {
      setTopicPages([]);
      setScope("document");
      setUnit("");
      return;
    }
    try {
      const coverage = await getCoverage(syllabusId);
      const topic = topicOptions.find((item) => item.id === id);
      const row = coverage.topics.find((item) => item.topic_id === id);
      const sourceDocumentId = row?.documents[0];
      setTopicPages(
        row?.pages_by_document?.find((item) => item.document_id === sourceDocumentId)?.pages ??
          row?.pages ??
          [],
      );
      setUnit(topic?.title ?? "");
      setScope("unit");
      if (sourceDocumentId) {
        setSelected(sourceDocumentId);
      } else {
        setActionError("No notes for this topic: upload notes covering it.");
      }
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not load syllabus coverage.");
    }
  };

  const chooseDocument = async (id: number) => {
    setSelected(id || null);
    setJob(undefined);
    if (!topicId || !syllabusId || !id) return;
    try {
      const coverage = await getCoverage(syllabusId);
      const row = coverage.topics.find((item) => item.topic_id === topicId);
      setTopicPages(
        row?.pages_by_document?.find((item) => item.document_id === id)?.pages ?? [],
      );
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not load topic pages.");
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Study sheet"
        description="A concise, source-grounded revision sheet with page links."
      />
      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 p-4">
          <label className="grid gap-1 text-sm font-medium" htmlFor="summary-doc">
            Document
            <select
              id="summary-doc"
              className="min-h-10 rounded-md border border-border bg-background px-3"
              value={selected ?? ""}
              onChange={(event) => void chooseDocument(Number(event.target.value) || 0)}
            >
              <option value="">Choose a document</option>
              {docs.data
                ?.filter((doc) => doc.status === "ready")
                .map((doc) => (
                  <option key={doc.id} value={doc.id}>
                    {doc.title}
                  </option>
                ))}
            </select>
          </label>
          <label className="grid gap-1 text-sm font-medium" htmlFor="sheet-syllabus">
            Syllabus
            <select id="sheet-syllabus" className="min-h-10 rounded-md border border-border bg-background px-3" value={syllabusId ?? ""} onChange={(event) => void chooseSyllabus(Number(event.target.value) || 0)}>
              <option value="">Choose syllabus</option>
              {syllabi.map((syllabus) => <option key={syllabus.id} value={syllabus.id}>{syllabus.title}{syllabus.active ? " · active" : ""}</option>)}
            </select>
          </label>
          {topicOptions.length > 0 && <label className="grid gap-1 text-sm font-medium" htmlFor="sheet-topic">
            Syllabus unit/topic
            <select id="sheet-topic" className="min-h-10 rounded-md border border-border bg-background px-3" value={topicId ?? ""} onChange={(event) => void chooseTopic(Number(event.target.value) || 0)}>
              <option value="">Whole document</option>
              {topicOptions.map((topic) => <option key={topic.id ?? topic.title} value={topic.id}>{topic.title}</option>)}
            </select>
          </label>}
          <label className="grid gap-1 text-sm font-medium" htmlFor="sheet-length">
            Length
            <select
              id="sheet-length"
              className="min-h-10 rounded-md border border-border bg-background px-3"
              value={length}
              onChange={(event) => {
                setLength(event.target.value as Length);
                setJob(undefined);
              }}
            >
              <option value="short">Short · about 1 page</option>
              <option value="standard">Standard · about 2 pages</option>
              <option value="detailed">Detailed · about 3 pages</option>
            </select>
          </label>
          <label className="grid gap-1 text-sm font-medium" htmlFor="sheet-scope">
            Scope
            <select
              id="sheet-scope"
              className="min-h-10 rounded-md border border-border bg-background px-3"
              value={scope}
              onChange={(event) => {
                setScope(event.target.value as Scope);
                setJob(undefined);
              }}
            >
              <option value="document">Whole document</option>
              <option value="unit">Syllabus unit</option>
            </select>
          </label>
          {scope === "unit" ? (
            <label className="grid gap-1 text-sm font-medium" htmlFor="sheet-unit">
              Unit or topic
              <input
                id="sheet-unit"
                className="min-h-10 rounded-md border border-border bg-background px-3"
                value={unit}
                onChange={(event) => {
                  setUnit(event.target.value);
                  setJob(undefined);
                }}
                placeholder="e.g. Unit III: RNN"
              />
            </label>
          ) : null}
          <Button
            disabled={
              selected === null ||
              points.isFetching ||
              (scope === "unit" && !unit.trim())
            }
            onClick={() => void start()}
          >
            Generate study sheet
          </Button>
        </CardContent>
      </Card>

      {points.data &&
      ["queued", "running"].includes(points.data.status) ? (
        <div aria-live="polite">
          <p className="mb-1 text-sm">
            {points.data.stage ?? "Preparing study sheet"} · {points.data.progress}%
          </p>
          <progress
            className="h-2 w-full accent-primary"
            max={100}
            value={points.data.progress}
            aria-label="Study sheet generation progress"
          />
        </div>
      ) : null}
      {points.data?.status === "failed" ? (
        <p role="alert">{points.data.error ?? "Study sheet generation failed."}</p>
      ) : null}
      {points.error ? (
        <p role="alert">
          {points.error instanceof Error
            ? points.error.message
            : "Could not retrieve the study sheet."}
        </p>
      ) : null}
      {actionError ? <p role="alert">{actionError}</p> : null}
      {actionError?.startsWith("No notes for this topic") ? <Link className="text-sm underline" href="/library">Upload notes covering this topic</Link> : null}

      {result ? (
        <article className="mx-auto max-w-[720px] space-y-8 text-[17px] leading-[1.65]">
          <header className="space-y-2 border-b border-border pb-4">
            <h2 className="text-3xl font-bold tracking-tight">Study sheet</h2>
            <p className="text-sm text-muted-foreground">
              {result.word_count}/{result.word_budget} words ·{" "}
              {result.length[0].toUpperCase() + result.length.slice(1)} ·{" "}
              {result.scope === "unit" ? result.unit : "Whole document"}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={() => void copyResult()}>
                Copy
              </Button>
              <Button variant="outline" onClick={() => void exportResult("pdf")}>
                Export PDF
              </Button>
              <Button variant="outline" onClick={() => void exportResult("docx")}>
                Export DOCX
              </Button>
              <Button variant="outline" onClick={() => void start(true)}>
                Regenerate
              </Button>
            </div>
          </header>

          <section className="space-y-3">
            <h3 className="text-2xl font-semibold">The crux</h3>
            <ul className="space-y-4">
              {result.crux.map((item, index) => (
                <GroundedPoint key={`crux-${index}`} item={item} documentId={selected!} />
              ))}
            </ul>
          </section>
          <section className="space-y-3">
            <h3 className="text-2xl font-semibold">Must-know points</h3>
            <ul className="space-y-4">
              {result.must_know.map((item, index) => (
                <GroundedPoint key={`must-${index}`} item={item} documentId={selected!} />
              ))}
            </ul>
          </section>
          {result.sections.map((section, index) => (
            <section key={`${section.title}-${index}`} className="space-y-3">
              <h3 className="text-2xl font-semibold">
                {section.title}{" "}
                <span className="text-sm font-normal text-muted-foreground">
                  pp. {section.page_start}–{section.page_end}
                </span>
              </h3>
              <ul className="space-y-4">
                {section.items.map((item, itemIndex) => (
                  <GroundedPoint
                    key={`${section.title}-${itemIndex}`}
                    item={item}
                    documentId={selected!}
                  />
                ))}
              </ul>
            </section>
          ))}
          <section className="space-y-3">
            <h3 className="text-2xl font-semibold">Formulas and algorithms</h3>
            <ul className="space-y-4">
              {result.formulas.map((item, index) => (
                <GroundedPoint key={`formula-${index}`} item={item} documentId={selected!} />
              ))}
            </ul>
          </section>
          <section className="space-y-3">
            <h3 className="text-2xl font-semibold">Common mistakes and exam tips</h3>
            <ul className="space-y-4">
              {result.exam_tips.map((item, index) => (
                <GroundedPoint key={`tip-${index}`} item={item} documentId={selected!} />
              ))}
            </ul>
          </section>
          <section className="space-y-3">
            <h3 className="text-2xl font-semibold">Self-check</h3>
            <ol className="list-decimal space-y-4 pl-6">
              {result.self_check.map((item, index) => (
                <li key={`question-${index}`}>
                  <p>{item.question}</p>
                  <p className="text-muted-foreground">Answer: {item.answer}</p>
                  <PageChip documentId={selected!} page={item.page} />
                  <Evidence sentence={item.evidence_sentence} />
                </li>
              ))}
            </ol>
          </section>
          <details className="border-t border-border pt-3 text-sm text-muted-foreground">
            <summary className="cursor-pointer">Generation details</summary>
            <p className="mt-2">
              Requested: {result.engine_requested}; used: {result.engine_used}
              {result.fallback_reason ? ` · ${result.fallback_reason}` : ""}
            </p>
            <p>Every point is retained only when its evidence occurs in the cited source page.</p>
          </details>
        </article>
      ) : null}
    </div>
  );
}
