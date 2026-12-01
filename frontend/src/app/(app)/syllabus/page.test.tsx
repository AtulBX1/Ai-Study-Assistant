import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ listSyllabi: vi.fn(), listDocuments: vi.fn(), previewSyllabus: vi.fn(), getCoverage: vi.fn(), getSyllabus: vi.fn(), getImportantQuestions: vi.fn(), createSyllabus: vi.fn(), addTopic: vi.fn(), editTopic: vi.fn(), deleteTopic: vi.fn() }));
vi.mock("@/lib/syllabus", () => mocks);
vi.mock("@/lib/documents", () => ({ listDocuments: mocks.listDocuments }));
import SyllabusPage from "./page";

beforeEach(() => { vi.clearAllMocks(); mocks.listSyllabi.mockResolvedValue([{ id: 1, title: "Networks" }]); mocks.listDocuments.mockResolvedValue([]); mocks.getCoverage.mockResolvedValue({ percent: 50, topics: [{ topic_id: 8, title: "Routing", chunks: 3, pages: [2, 3], documents: [4], status: "covered" }, { topic_id: 9, title: "Security", chunks: 0, pages: [], documents: [], status: "no notes" }] }); mocks.getSyllabus.mockResolvedValue({ id: 1, title: "Networks", tree: [{ id: 8, title: "Routing", order: 0, children: [] }, { id: 9, title: "Security", order: 1, children: [] }] }); mocks.previewSyllabus.mockResolvedValue([{ title: "Routing", order: 0, children: [] }]); });
afterEach(cleanup);

describe("syllabus", () => {
  it("previews parsed topics and displays coverage with topic actions", async () => {
    render(<SyllabusPage />);
    expect(await screen.findByText("Syllabus coverage: 50%")).toBeTruthy();
    expect(screen.getByText(/No document source attached/)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Quiz" })[0].closest("a")?.getAttribute("href")).toContain("syllabusId=1&topicId=8");
    expect(screen.getAllByRole("button", { name: "Flashcards" })[0].closest("a")?.getAttribute("href")).toContain("syllabusId=1&topicId=8");
    fireEvent.change(screen.getByLabelText("Paste syllabus"), { target: { value: "1. Routing" } });
    fireEvent.click(screen.getByRole("button", { name: "Preview topics" }));
    expect(await screen.findByDisplayValue("Routing")).toBeTruthy();
    expect(mocks.previewSyllabus).toHaveBeenCalledWith("1. Routing");
  });

  it("shows a grounded question batch with note evidence", async () => {
    mocks.getImportantQuestions.mockResolvedValue({ status: "grounded", items: [{ type: "short", question: "What is routing?", model_answer_outline: ["Routing forwards packets."], evidence_quote: "Routing forwards packets between networks.", label: "From your notes (p.2)", page: 2, difficulty: "easy", importance_rank: 1, importance_score: 4 }] });
    render(<SyllabusPage />);
    fireEvent.click(await screen.findAllByRole("button", { name: "Important questions" }).then((buttons) => buttons[0]));
    expect(await screen.findByText(/What is routing\?/)).toBeTruthy();
    expect(screen.getByText(/Routing forwards packets between networks/)).toBeTruthy();
    expect(mocks.getImportantQuestions).toHaveBeenCalledWith(1, 8);
  });
});
