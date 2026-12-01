import { apiClient, unwrapApiResult } from "@/lib/api";
import { normalizeApiError } from "@/lib/errors";

type JsonRecord = Record<string, unknown>;

export type Flashcard = {
  id: number;
  front: string;
  back: string;
  sourcePage: number;
  evidenceSentence: string;
  sourceType: string;
  documentId: number;
  deck: string | null;
  interval: number;
  repetitions: number;
  suspended: boolean;
  syllabusTopicId?: number | null;
};

export type FlashcardDeckStats = {
  documentId: number;
  deck: string;
  total: number;
  due: number;
  suspended: number;
};

export type FlashcardRating = "Again" | "Hard" | "Good" | "Easy";

function isRecord(value: unknown): value is JsonRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function requiredNumber(value: unknown, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(`The flashcard response did not contain a valid ${label}.`);
  }
  return value;
}

function cardFrom(value: unknown): Flashcard {
  if (!isRecord(value)) throw new Error("The flashcard response was invalid.");
  return {
    id: requiredNumber(value.id, "card id"),
    front: typeof value.front === "string" ? value.front : "",
    back: typeof value.back === "string" ? value.back : "",
    sourcePage: requiredNumber(value.source_page, "source page"),
    evidenceSentence: typeof value.evidence_sentence === "string" ? value.evidence_sentence : "",
    sourceType: typeof value.source_type === "string" ? value.source_type : "unknown",
    documentId: requiredNumber(value.document_id, "document id"),
    deck: typeof value.deck === "string" ? value.deck : null,
    interval: typeof value.interval === "number" ? value.interval : 0,
    repetitions: typeof value.repetitions === "number" ? value.repetitions : 0,
    suspended: value.suspended === true,
    syllabusTopicId: typeof value.syllabus_topic_id === "number" ? value.syllabus_topic_id : null,
  };
}

export async function generateSyllabusFlashcards(
  syllabusId: number,
  topicId: number,
  count = 30,
): Promise<{ created: number; requested: number }> {
  const client = apiClient as unknown as {
    POST: (
      path: string,
      options: { params: { path: { syllabus_id: number; topic_id: number }; query: { count: number } } },
    ) => Promise<Parameters<typeof unwrapApiResult>[0]>;
  };
  const value: unknown = unwrapApiResult(await client.POST(
    "/study/syllabi/{syllabus_id}/topics/{topic_id}/flashcards/generate",
    { params: { path: { syllabus_id: syllabusId, topic_id: topicId }, query: { count } } },
  ));
  if (!isRecord(value) || typeof value.created !== "number") {
    throw new Error("The syllabus flashcard response was invalid.");
  }
  return {
    created: value.created,
    requested: typeof value.requested === "number" ? value.requested : count,
  };
}

export async function getDueFlashcards(
  documentId?: number,
): Promise<Flashcard[]> {
  const result =
    documentId === undefined
      ? await apiClient.GET("/study/flashcards/due")
      : await apiClient.GET("/study/flashcards/due", {
          params: { query: { document_id: documentId } },
        });
  const data: unknown = unwrapApiResult(result);
  if (!Array.isArray(data)) throw new Error("The due flashcards response was invalid.");
  return data.map(cardFrom);
}

export async function getFlashcardDeckStats(
  documentId: number,
): Promise<FlashcardDeckStats> {
  const result = await apiClient.GET(
    "/study/documents/{document_id}/flashcards/stats",
    { params: { path: { document_id: documentId } } },
  );
  const data: unknown = unwrapApiResult(result);
  if (!isRecord(data)) throw new Error("The flashcard deck response was invalid.");
  return {
    documentId: requiredNumber(data.document_id, "document id"),
    deck: typeof data.deck === "string" ? data.deck : "Flashcards",
    total: requiredNumber(data.total, "card count"),
    due: requiredNumber(data.due, "due card count"),
    suspended: typeof data.suspended === "number" ? data.suspended : 0,
  };
}

export async function generateFlashcards(
  documentId: number,
  options: { count?: number; page_start?: number; page_end?: number; chapter?: string } = {},
): Promise<{ created: number; requested: number; createdBySource: Record<string, number>; shortfallReasons: Record<string, number>; pipelineStages: Record<string, string> }> {
  const result = await apiClient.POST(
    "/study/documents/{document_id}/flashcards/generate",
    { params: { path: { document_id: documentId }, query: options } },
  );
  const data: unknown = unwrapApiResult(result);
  if (!isRecord(data) || typeof data.created !== "number") {
    throw new Error("The flashcard generation response was invalid.");
  }
  const bySource = isRecord(data.created_by_source) ? data.created_by_source : {};
  const reasons = isRecord(data.shortfall_reasons) ? data.shortfall_reasons : {};
  const stages = isRecord(data.pipeline_stages) ? data.pipeline_stages : {};
  return { created: data.created, requested: typeof data.requested === "number" ? data.requested : options.count ?? 30, createdBySource: Object.fromEntries(Object.entries(bySource).filter((entry): entry is [string, number] => typeof entry[1] === "number")), shortfallReasons: Object.fromEntries(Object.entries(reasons).filter((entry): entry is [string, number] => typeof entry[1] === "number")), pipelineStages: Object.fromEntries(Object.entries(stages).filter((entry): entry is [string, string] => typeof entry[1] === "string")) };
}

export async function reviewFlashcard(
  cardId: number,
  rating: FlashcardRating,
): Promise<{ interval: number | null }> {
  const result = await apiClient.POST(
    "/study/flashcards/{card_id}/review",
    {
      params: { path: { card_id: cardId } },
      body: { rating },
    },
  );
  const data: unknown = unwrapApiResult(result);
  if (!isRecord(data)) throw new Error("The flashcard review response was invalid.");
  const card = isRecord(data.card) ? data.card : null;
  return {
    interval: card && typeof card.interval === "number" ? card.interval : null,
  };
}

export async function suspendFlashcard(cardId: number): Promise<void> {
  const result = await apiClient.PATCH("/study/flashcards/{card_id}", {
    params: { path: { card_id: cardId } },
    body: { suspended: true },
  });
  unwrapApiResult(result);
}

export async function deleteFlashcard(cardId: number): Promise<void> {
  const result = await apiClient.DELETE("/study/flashcards/{card_id}", {
    params: { path: { card_id: cardId } },
  });
  if (!result.response.ok) {
    throw normalizeApiError(result.response.status, result.error);
  }
}
