import { apiClient, unwrapApiResult } from "@/lib/api";
import type { components } from "@/lib/api/schema";
import { normalizeApiError } from "@/lib/errors";

export type DocumentRecord = components["schemas"]["DocumentResponse"];

export type DocumentPageRecord = components["schemas"]["DocumentPageResponse"];
export type DocumentStatusEvent = {
  document_id: number;
  status: string;
  progress: number;
  error_message: string | null;
};

export type KeyTerm = {
  term: string;
  page: number;
  definition?: string;
};

export type KeyPointItem = {
  kind?: string;
  text: string;
  evidence_sentence: string;
  page: number;
};
export type KeyPointsResult = {
  id?: number;
  engine_requested: string;
  engine_used: string;
  fallback_reason?: string | null;
  length: "short" | "standard" | "detailed";
  scope: "document" | "unit";
  unit?: string | null;
  word_count: number;
  word_budget: number;
  crux: KeyPointItem[];
  must_know: KeyPointItem[];
  sections: Array<{
    title: string;
    page_start: number;
    page_end: number;
    items: KeyPointItem[];
  }>;
  formulas: KeyPointItem[];
  exam_tips: KeyPointItem[];
  self_check: Array<{
    question: string;
    answer: string;
    evidence_sentence: string;
    page: number;
  }>;
};
export type KeyPointsJob = {
  job_id?: string;
  status: string;
  progress: number;
  stage?: string;
  result?: KeyPointsResult;
  error?: string;
};

export const DOCUMENT_PAGE_SIZE = 20;

export async function listDocuments(
  offset: number,
  limit = DOCUMENT_PAGE_SIZE,
): Promise<DocumentRecord[]> {
  const result = await apiClient.GET("/documents", {
    params: { query: { limit, offset } },
  });
  return unwrapApiResult(result);
}

export async function getDocument(id: number): Promise<DocumentRecord> {
  const result = await apiClient.GET("/documents/{document_id}", {
    params: { path: { document_id: id } },
  });
  return unwrapApiResult(result);
}

export async function updateDocumentPrivacy(id: number, isPrivate: boolean): Promise<DocumentRecord> {
  const response = await authorizedDocumentFetch(`/documents/${id}`, undefined, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ is_private: isPrivate }),
  });
  const body: unknown = await response.json();
  if (!response.ok) throw normalizeApiError(response.status, body);
  return body as DocumentRecord;
}

export async function getDocumentStatus(id: number): Promise<DocumentRecord> {
  const result = await apiClient.GET("/documents/{document_id}/status", {
    params: { path: { document_id: id } },
  });
  return unwrapApiResult(result);
}

export async function deleteDocument(id: number): Promise<void> {
  const result = await apiClient.DELETE("/documents/{document_id}", {
    params: { path: { document_id: id } },
  });
  if (!result.response.ok) {
    throw normalizeApiError(result.response.status, result.error);
  }
}

export async function reindexDocument(id: number): Promise<void> {
  const result = await apiClient.POST("/documents/{document_id}/reindex", {
    params: { path: { document_id: id } },
  });
  unwrapApiResult(result);
}

export async function getDocumentPage(
  documentId: number,
  pageNumber: number,
): Promise<DocumentPageRecord> {
  const result = await apiClient.GET(
    "/documents/{document_id}/pages/{page_number}",
    { params: { path: { document_id: documentId, page_number: pageNumber } } },
  );
  return unwrapApiResult(result);
}

type GlossaryResponse = {
  items: Array<{
    term: string;
    definition?: string;
    page?: number;
    pages?: number[];
  }>;
  total: number;
  limit: number;
  offset: number;
};

function isGlossaryResponse(value: unknown): value is GlossaryResponse {
  return (
    typeof value === "object" &&
    value !== null &&
    "items" in value &&
    Array.isArray(value.items) &&
    "total" in value &&
    typeof value.total === "number"
  );
}

export async function getDocumentKeyTerms(
  documentId: number,
): Promise<KeyTerm[]> {
  const result = await apiClient.GET(
    "/study/documents/{document_id}/glossary",
    {
      params: {
        path: { document_id: documentId },
        query: { limit: 100, offset: 0 },
      },
    },
  );
  const payload: unknown = unwrapApiResult(result);
  if (!isGlossaryResponse(payload)) {
    throw new Error("The document glossary response was invalid.");
  }
  return payload.items.flatMap((item) => {
    const pages = item.pages ?? (typeof item.page === "number" ? [item.page] : []);
    return pages
      .filter((page) => Number.isInteger(page) && page > 0)
      .map((page) => ({
        term: item.term,
        page,
        ...(item.definition ? { definition: item.definition } : {}),
      }));
  });
}

export async function downloadDocument(
  id: number,
  signal?: AbortSignal,
): Promise<Blob> {
  const response = await authorizedDocumentFetch(
    `/documents/${id}/download`,
    signal,
  );
  if (!response.ok) {
    let detail: unknown;
    try {
      detail = await response.json();
    } catch {
      detail = undefined;
    }
    throw normalizeApiError(response.status, detail);
  }
  return response.blob();
}

export async function getDocumentPageImage(
  id: number,
  pageNumber: number,
  signal?: AbortSignal,
): Promise<Blob> {
  const response = await authorizedDocumentFetch(
    `/documents/${id}/pages/${pageNumber}/image`,
    signal,
  );
  if (!response.ok) {
    let detail: unknown;
    try {
      detail = await response.json();
    } catch {
      detail = undefined;
    }
    throw normalizeApiError(response.status, detail);
  }
  return response.blob();
}

async function authorizedDocumentFetch(
  path: string,
  signal?: AbortSignal,
  init: RequestInit = {},
): Promise<Response> {
  const { apiBaseUrl } = await import("@/lib/api");
  const { getAccessToken, refreshSession } = await import("@/lib/session");
  const request = () => {
    const headers = new Headers();
    const token = getAccessToken();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    return fetch(`${apiBaseUrl}${path}`, { ...init, headers: new Headers({ ...Object.fromEntries(headers), ...Object.fromEntries(new Headers(init.headers)) }), signal });
  };
  let response = await request();
  if (response.status === 401 && (await refreshSession())) {
    response = await request();
  }
  return response;
}

export async function requestKeyPoints(
  id: number,
  options: {
    length: KeyPointsResult["length"];
    scope: KeyPointsResult["scope"];
    unit?: string;
    pages?: number[];
  },
  regenerate = false,
): Promise<KeyPointsJob> {
  const query = new URLSearchParams({
    engine: "llm",
    length: options.length,
    scope: options.scope,
    regenerate: String(regenerate),
  });
  if (options.scope === "unit" && options.unit) query.set("unit", options.unit);
  if (options.pages?.length) query.set("pages", options.pages.join(","));
  const response = await authorizedDocumentFetch(
    `/documents/${id}/key-points?${query.toString()}`,
    undefined,
    { method: "POST" },
  );
  const body = await response.json();
  if (!response.ok) throw normalizeApiError(response.status, body);
  return body as KeyPointsJob;
}

export async function readKeyPoints(
  id: number,
  jobId?: string,
  options: {
    length: KeyPointsResult["length"];
    scope: KeyPointsResult["scope"];
    unit?: string;
    pages?: number[];
  } = { length: "standard", scope: "document" },
): Promise<KeyPointsJob> {
  const query = new URLSearchParams(
    jobId
      ? { job_id: jobId }
      : {
          engine: "llm",
          length: options.length,
          scope: options.scope,
        },
  );
  if (!jobId && options.scope === "unit" && options.unit) {
    query.set("unit", options.unit);
  }
  if (!jobId && options.pages?.length) query.set("pages", options.pages.join(","));
  const response = await authorizedDocumentFetch(
    `/documents/${id}/key-points?${query.toString()}`,
  );
  const body = await response.json();
  if (!response.ok) throw normalizeApiError(response.status, body);
  return body as KeyPointsJob;
}

export async function getPublicProfile(): Promise<{
  public_handle: string;
  show_on_leaderboards: boolean;
}> {
  const result = await apiClient.GET("/auth/profile");
  const payload: unknown = unwrapApiResult(result);
  if (
    typeof payload !== "object" ||
    payload === null ||
    !("public_handle" in payload) ||
    typeof payload.public_handle !== "string" ||
    !("show_on_leaderboards" in payload) ||
    typeof payload.show_on_leaderboards !== "boolean"
  ) {
    throw new Error("The profile response was invalid.");
  }
  return {
    public_handle: payload.public_handle,
    show_on_leaderboards: payload.show_on_leaderboards,
  };
}

export async function updatePublicProfile(input: {
  public_handle?: string;
  show_on_leaderboards?: boolean;
}) {
  const result = await apiClient.PATCH("/auth/profile", { body: input });
  return unwrapApiResult(result);
}
