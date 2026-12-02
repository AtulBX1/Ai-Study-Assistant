import { apiBaseUrl } from "@/lib/api";
import { normalizeApiError } from "@/lib/errors";
import { getAccessToken } from "@/lib/session";

export type ParsedSyllabusUnit = {
  id: number;
  position: number;
  number: string;
  title: string;
  topics: string[];
};

export type ParsedSyllabus = {
  id: string;
  course_title: string;
  filename: string;
  generator: string;
  created_at: string;
  units: ParsedSyllabusUnit[];
};

export type ParsedSyllabusSummary = Omit<ParsedSyllabus, "units">;

async function request<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  const token = getAccessToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(`${apiBaseUrl}${path}`, { ...init, headers });
  if (response.status === 204) return undefined as T;
  const payload: unknown = await response.json();
  if (!response.ok) throw normalizeApiError(response.status, payload);
  return payload as T;
}

export function listParsedSyllabi(): Promise<ParsedSyllabusSummary[]> {
  return request("/syllabi");
}

export function getParsedSyllabus(id: string): Promise<ParsedSyllabus> {
  return request(`/syllabi/${encodeURIComponent(id)}`);
}

export function uploadSyllabus(
  file: File,
  isPrivate: boolean,
): Promise<ParsedSyllabus> {
  const body = new FormData();
  body.append("file", file);
  body.append("is_private", String(isPrivate));
  return request("/syllabi", { method: "POST", body });
}

export function editSyllabusUnit(
  syllabusId: string,
  unitId: number,
  input: { title?: string; topics?: string[]; delete?: boolean },
): Promise<unknown> {
  return request(
    `/syllabi/${encodeURIComponent(syllabusId)}/units/${unitId}`,
    { method: "PATCH", body: JSON.stringify(input) },
  );
}

export function deleteParsedSyllabus(id: string): Promise<void> {
  return request(`/syllabi/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function generateUnitQuiz(
  syllabusId: string,
  unitId: number,
  count = 10,
): Promise<{ id: number; generator: string; produced: number }> {
  return request(
    `/syllabi/${encodeURIComponent(syllabusId)}/units/${unitId}/quiz?count=${count}`,
    { method: "POST" },
  );
}
