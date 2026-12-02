import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  deleteParsedSyllabus: vi.fn(),
  editSyllabusUnit: vi.fn(),
  generateUnitQuiz: vi.fn(),
  getParsedSyllabus: vi.fn(),
  listParsedSyllabi: vi.fn(),
  push: vi.fn(),
  uploadSyllabus: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push }),
}));
vi.mock("@/lib/syllabus-upload", () => mocks);
import SyllabusPage from "./page";

const parsed = {
  id: "ai-1",
  course_title: "Networks",
  filename: "networks.pdf",
  generator: "groq:gpt-oss-120b",
  created_at: "2026-01-01T00:00:00Z",
  units: [
    {
      id: 8,
      position: 0,
      number: "I",
      title: "Routing",
      topics: ["Distance-vector routing", "Link-state routing"],
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.listParsedSyllabi.mockResolvedValue([
    {
      id: parsed.id,
      course_title: parsed.course_title,
      filename: parsed.filename,
      generator: parsed.generator,
      created_at: parsed.created_at,
    },
  ]);
  mocks.getParsedSyllabus.mockResolvedValue(parsed);
  mocks.editSyllabusUnit.mockResolvedValue({});
  mocks.deleteParsedSyllabus.mockResolvedValue(undefined);
});
afterEach(cleanup);

describe("syllabus upload and units", () => {
  it("shows parsed units and the actual provider label", async () => {
    render(<SyllabusPage />);
    expect(await screen.findByText("Unit I: Routing")).toBeTruthy();
    expect(screen.getByText("Parsed by AI (Groq gpt-oss-120b)")).toBeTruthy();
    expect(screen.getByText("Topics (2)")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Generate quiz (10 questions)" }),
    ).toBeTruthy();
  });

  it("sends a selected PDF and privacy choice for parsing", async () => {
    mocks.uploadSyllabus.mockResolvedValue(parsed);
    render(<SyllabusPage />);
    const file = new File(["pdf"], "networks.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(screen.getByLabelText("Syllabus PDF"), {
      target: { files: [file] },
    });
    fireEvent.click(screen.getByLabelText("This syllabus is private"));
    fireEvent.click(screen.getByRole("button", { name: "Upload and parse" }));
    await waitFor(() =>
      expect(mocks.uploadSyllabus).toHaveBeenCalledWith(file, true),
    );
    expect(await screen.findByText("Unit I: Routing")).toBeTruthy();
  });

  it("disables quiz generation while a unit quiz is being created", async () => {
    let finish!: (value: { id: number; generator: string; produced: number }) => void;
    mocks.generateUnitQuiz.mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    render(<SyllabusPage />);
    const button = await screen.findByRole("button", {
      name: "Generate quiz (10 questions)",
    });
    fireEvent.click(button);
    expect(button.hasAttribute("disabled")).toBe(true);
    finish({ id: 42, generator: "groq:gpt-oss-120b", produced: 10 });
    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/quizzes/42"));
    expect(mocks.generateUnitQuiz).toHaveBeenCalledWith("ai-1", 8, 10);
  });
});
