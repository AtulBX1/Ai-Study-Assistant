"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/ui/page-header";
import { getSyllabusAnalytics, listSyllabi, type SyllabusSummary } from "@/lib/syllabus";

type Analytics = Awaited<ReturnType<typeof getSyllabusAnalytics>>;

export default function ProgressPage() {
  const [syllabus, setSyllabus] = useState<SyllabusSummary | null>(null);
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    void listSyllabi()
      .then(async (items) => {
        const selected = items.find((item) => item.active);
        if (!selected) return;
        const result = await getSyllabusAnalytics(selected.id);
        if (active) {
          setSyllabus(selected);
          setAnalytics(result);
        }
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : "Could not load syllabus progress.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  return (
    <main className="mx-auto max-w-5xl space-y-6 px-4 py-8">
      <PageHeader title="My Progress" description="Accuracy and weak areas across your active syllabus." />
      {loading && <p role="status">Loading syllabus progress…</p>}
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      {!loading && !syllabus && <section className="rounded border p-5">
        <p>No active syllabus yet. Set one to track progress by topic.</p>
        <Link className="mt-2 inline-block underline" href="/syllabus">Choose or create a syllabus</Link>
      </section>}
      {syllabus && analytics && <>
        <section className="space-y-2 rounded border p-5">
          <h2 className="font-semibold">{syllabus.title} syllabus progress</h2>
          <p>{analytics.progress_percent}% · {analytics.progress_topics} of {analytics.total_topics} topics at 70% or higher after at least 3 answers</p>
          <progress aria-label="Syllabus progress" className="h-3 w-full accent-primary" max={100} value={analytics.progress_percent} />
        </section>
        <section className="space-y-3">
          <h2 className="text-xl font-semibold">Topic accuracy</h2>
          {analytics.topics.map((topic) => (
            <article key={topic.topic_id} className="flex flex-wrap items-center justify-between gap-3 rounded border p-3">
              <div>
                <h3 className="font-medium">{topic.topic}</h3>
                <p className="text-sm text-muted-foreground">{topic.answers} answers · {topic.correct} correct</p>
              </div>
              <strong>{topic.accuracy_percent === null ? "Not practiced" : `${topic.accuracy_percent}%`}</strong>
              {topic.weak && <span className="rounded-full bg-destructive/10 px-2 py-1 text-sm text-destructive">Weak area</span>}
            </article>
          ))}
        </section>
        <section className="space-y-3">
          <h2 className="text-xl font-semibold">Weak areas</h2>
          {analytics.weak_areas.length
            ? analytics.weak_areas.map((topic) => <p key={topic.topic_id} className="rounded border p-3">{topic.topic} · {topic.accuracy_percent}% ({topic.answers} answers)</p>)
            : <p className="text-sm text-muted-foreground">No weak areas yet. Practice syllabus quizzes to build topic-level results.</p>}
        </section>
      </>}
    </main>
  );
}
