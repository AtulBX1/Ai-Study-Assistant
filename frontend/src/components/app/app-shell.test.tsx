import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { NavigationLinks } from "@/components/app/app-shell";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ replace: vi.fn() }),
}));

describe("main navigation", () => {
  it("hides routes that are still coming soon", () => {
    const { rerender } = render(
      <NavigationLinks isAdmin={false} onNavigate={vi.fn()} />,
    );
    expect(screen.queryByRole("link", { name: "Admin" })).toBeNull();

    rerender(<NavigationLinks isAdmin onNavigate={vi.fn()} />);
    expect(screen.queryByRole("link", { name: "Admin" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Lab" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Benchmarks" })).toBeNull();
  });
});
