import { describe, expect, it } from "vitest";
import { reportSummary } from "@/lib/quiz-study";

describe("quiz provider failure summary", () => {
  it("shows the provider error without claiming an offline fallback", () => {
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
    ).toBe("Hosted quiz provider: Gemini server error: 503. Generated 5 of 5 questions.");
  });
});
