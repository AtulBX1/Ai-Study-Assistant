import { describe, expect, it } from "vitest";
import { reportSummary } from "@/lib/quiz-study";

describe("quiz provider fallback summary", () => {
  it("shows the exact provider error and confirms offline fallback", () => {
    expect(
      reportSummary(
        {
          accepted: 5,
          fallback_reason: "ai_generation_failed",
          provider_error: "Gemini server error: 503",
        },
        5,
        5,
      ),
    ).toBe(
      "Quiz provider: Gemini server error: 503. Offline fallback used. Generated 5 of 5 questions.",
    );
  });
});
