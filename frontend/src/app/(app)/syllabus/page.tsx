"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import {
  deleteParsedSyllabus,
  editSyllabusUnit,
  generateUnitQuiz,
  getParsedSyllabus,
  listParsedSyllabi,
  uploadSyllabus,
  type ParsedSyllabus,
  type ParsedSyllabusSummary,
  type ParsedSyllabusUnit,
} from "@/lib/syllabus-upload";

function parsedByLabel(generator: string): string {
  const [provider, ...modelParts] = generator.split(":");
  const model = modelParts.join(":").replace(/^openai\//, "");
  const providerName = provider
    ? `${provider[0].toUpperCase()}${provider.slice(1)}`
    : "AI";
  return `Parsed by AI (${providerName}${model ? ` ${model}` : ""})`;
}

export default function SyllabusPage() {
  const router = useRouter();
  const [items, setItems] = useState<ParsedSyllabusSummary[]>([]);
  const [syllabus, setSyllabus] = useState<ParsedSyllabus | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [isPrivate, setIsPrivate] = useState(false);
  const [loading, setLoading] = useState(false);
  const [quizLoading, setQuizLoading] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [edits, setEdits] = useState<
    Record<number, { title: string; topics: string }>
  >({});

  useEffect(() => {
    void listParsedSyllabi()
      .then((loaded) => {
        setItems(loaded);
        if (loaded[0]) setSelectedId(loaded[0].id);
      })
      .catch((reason: unknown) =>
        setError(
          reason instanceof Error ? reason.message : "Unable to load syllabi.",
        ),
      );
  }, []);

  useEffect(() => {
    if (!selectedId) {
      setSyllabus(null);
      return;
    }
    void getParsedSyllabus(selectedId)
      .then((loaded) => {
        setSyllabus(loaded);
        setEdits({});
      })
      .catch((reason: unknown) =>
        setError(
          reason instanceof Error ? reason.message : "Unable to load syllabus.",
        ),
      );
  }, [selectedId]);

  async function handleUpload() {
    if (!file) return;
    setLoading(true);
    setError("");
    try {
      const uploaded = await uploadSyllabus(file, isPrivate);
      setSyllabus(uploaded);
      setSelectedId(uploaded.id);
      setItems((current) => [
        uploaded,
        ...current.filter((item) => item.id !== uploaded.id),
      ]);
      setFile(null);
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Could not parse syllabus.",
      );
    } finally {
      setLoading(false);
    }
  }

  async function refreshSyllabus() {
    if (!selectedId) return;
    const updated = await getParsedSyllabus(selectedId);
    setSyllabus(updated);
    setEdits({});
  }

  async function saveUnit(unit: ParsedSyllabusUnit) {
    const edit = edits[unit.id];
    if (!edit || !selectedId) return;
    setError("");
    try {
      await editSyllabusUnit(selectedId, unit.id, {
        title: edit.title,
        topics: edit.topics
          .split("\n")
          .map((topic) => topic.trim())
          .filter(Boolean),
      });
      await refreshSyllabus();
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Could not update this unit.",
      );
    }
  }

  async function removeUnit(unit: ParsedSyllabusUnit) {
    if (!selectedId) return;
    setError("");
    try {
      await editSyllabusUnit(selectedId, unit.id, { delete: true });
      await refreshSyllabus();
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Could not delete this unit.",
      );
    }
  }

  async function removeSyllabus() {
    if (!syllabus) return;
    setError("");
    try {
      await deleteParsedSyllabus(syllabus.id);
      const remaining = items.filter((item) => item.id !== syllabus.id);
      setItems(remaining);
      setSelectedId(remaining[0]?.id ?? "");
      setSyllabus(null);
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Could not delete syllabus.",
      );
    }
  }

  async function createQuiz(unit: ParsedSyllabusUnit) {
    if (!syllabus) return;
    setQuizLoading(unit.id);
    setError("");
    try {
      const quiz = await generateUnitQuiz(syllabus.id, unit.id, 10);
      router.push(`/quizzes/${quiz.id}`);
    } catch (reason) {
      setError(
        reason instanceof Error ? reason.message : "Could not generate quiz.",
      );
    } finally {
      setQuizLoading(null);
    }
  }

  return (
    <main className="mx-auto w-full max-w-5xl space-y-6 px-4 py-8">
      <PageHeader
        title="Syllabus"
        description="Upload a syllabus PDF to organize its units and make a quiz for each one."
      />
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}

      <Card>
        <CardContent className="space-y-4 p-5">
          <h2 className="font-semibold">Upload syllabus PDF</h2>
          <input
            aria-label="Syllabus PDF"
            accept=".pdf,application/pdf"
            className="block w-full rounded border bg-background p-2"
            type="file"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
          <label className="flex items-center gap-2 text-sm">
            <input
              checked={isPrivate}
              onChange={(event) => setIsPrivate(event.target.checked)}
              type="checkbox"
            />
            This syllabus is private
          </label>
          <Button disabled={!file || loading} onClick={() => void handleUpload()}>
            {loading ? "Parsing syllabus..." : "Upload and parse"}
          </Button>
        </CardContent>
      </Card>

      {items.length > 0 && (
        <label className="block text-sm">
          Saved syllabi
          <select
            aria-label="Saved syllabi"
            className="ml-2 rounded border bg-background p-2"
            value={selectedId}
            onChange={(event) => setSelectedId(event.target.value)}
          >
            {items.map((item) => (
              <option key={item.id} value={item.id}>
                {item.course_title}
              </option>
            ))}
          </select>
        </label>
      )}

      {syllabus && (
        <section className="space-y-4" aria-label="Parsed syllabus">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <h2 className="text-2xl font-semibold">{syllabus.course_title}</h2>
              <p className="text-sm text-muted-foreground">
                {parsedByLabel(syllabus.generator)}
              </p>
              <p className="text-sm text-muted-foreground">{syllabus.filename}</p>
            </div>
            <Button variant="outline" onClick={() => void removeSyllabus()}>
              Delete syllabus
            </Button>
          </div>

          {syllabus.units.map((unit) => {
            const edit = edits[unit.id] ?? {
              title: unit.title,
              topics: unit.topics.join("\n"),
            };
            const busy = quizLoading === unit.id;
            return (
              <Card key={unit.id}>
                <CardContent className="space-y-3 p-5">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <h3 className="text-lg font-semibold">
                      Unit {unit.number}: {unit.title}
                    </h3>
                    <Button
                      disabled={busy}
                      onClick={() => void createQuiz(unit)}
                    >
                      {busy
                        ? "Generating quiz..."
                        : "Generate quiz (10 questions)"}
                    </Button>
                  </div>
                  <details>
                    <summary className="cursor-pointer text-sm font-medium">
                      Topics ({unit.topics.length})
                    </summary>
                    {unit.topics.length ? (
                      <ul className="ml-5 mt-2 list-disc space-y-1 text-sm">
                        {unit.topics.map((topic, index) => (
                          <li key={`${index}-${topic}`}>{topic}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="mt-2 text-sm text-muted-foreground">
                        No topics listed.
                      </p>
                    )}
                  </details>
                  <details>
                    <summary className="cursor-pointer text-sm font-medium">
                      Edit unit
                    </summary>
                    <div className="mt-3 space-y-3">
                      <label className="block text-sm">
                        Unit title
                        <input
                          aria-label={`Edit title for Unit ${unit.number}`}
                          className="mt-1 w-full rounded border bg-background p-2"
                          value={edit.title}
                          onChange={(event) =>
                            setEdits((current) => ({
                              ...current,
                              [unit.id]: { ...edit, title: event.target.value },
                            }))
                          }
                        />
                      </label>
                      <label className="block text-sm">
                        Topics (one per line)
                        <textarea
                          aria-label={`Edit topics for Unit ${unit.number}`}
                          className="mt-1 min-h-24 w-full rounded border bg-background p-2"
                          value={edit.topics}
                          onChange={(event) =>
                            setEdits((current) => ({
                              ...current,
                              [unit.id]: { ...edit, topics: event.target.value },
                            }))
                          }
                        />
                      </label>
                      <div className="flex gap-2">
                        <Button
                          size="sm"
                          onClick={() => void saveUnit(unit)}
                        >
                          Save unit
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => void removeUnit(unit)}
                        >
                          Delete unit
                        </Button>
                      </div>
                    </div>
                  </details>
                </CardContent>
              </Card>
            );
          })}
          {!syllabus.units.length && (
            <p className="text-sm text-muted-foreground">
              No units remain in this syllabus.
            </p>
          )}
        </section>
      )}
    </main>
  );
}
