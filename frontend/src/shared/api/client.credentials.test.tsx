import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ComparisonPage } from "../../features/comparisons/ComparisonPage";

import { createProject, deleteProject, downloadExport, getProjectStatus, listProjects } from "./client";

// B-13 (#42): the API identifies each browser by an HttpOnly cookie. The frontend and the
// API run on different origins (ports), so every call must opt in to sending it.
const fetchMock = vi.fn();
vi.stubGlobal("fetch", fetchMock);

function ok(body: unknown, headers: Record<string, string> = {}): Response {
  return {
    ok: true,
    status: 200,
    json: async () => body,
    blob: async () => new Blob(["photo_id\n"]),
    headers: new Headers(headers),
  } as unknown as Response;
}

describe("visitor cookie", () => {
  beforeEach(() => fetchMock.mockReset());

  it.each([
    ["listing recent culls", () => listProjects()],
    ["creating a cull", () => createProject()],
    ["reading a cull", () => getProjectStatus("project-1")],
  ])("is sent when %s", async (_, call) => {
    fetchMock.mockResolvedValueOnce(ok({}));

    await call();

    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: "include" });
  });

  it("is sent when deleting a cull", async () => {
    fetchMock.mockResolvedValueOnce({ ok: true, status: 204 } as Response);

    await deleteProject("project-1");

    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: "DELETE", credentials: "include" });
  });

  it("is sent when exporting the CSV", async () => {
    URL.createObjectURL = vi.fn(() => "blob:selectiq");
    URL.revokeObjectURL = vi.fn();
    fetchMock.mockResolvedValueOnce(ok({}, { "Content-Disposition": 'attachment; filename="cull.csv"' }));

    await downloadExport("project-1");

    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: "include" });
  });
});

describe("visitor cookie outside the shared client", () => {
  beforeEach(() => fetchMock.mockReset());

  it("is sent by the comparison page when loading and saving a choice", async () => {
    const pair = {
      projectId: "project-1",
      sequence: 1,
      budget: 5,
      completed: false,
      photoA: { photoId: "a", originalFilename: "a.jpg", imageUrl: "/projects/project-1/photos/a/content" },
      photoB: { photoId: "b", originalFilename: "b.jpg", imageUrl: "/projects/project-1/photos/b/content" },
    };
    fetchMock
      .mockResolvedValueOnce(ok(pair))
      .mockResolvedValueOnce(ok({ winnerId: "a" }))
      .mockResolvedValueOnce(ok({ ...pair, sequence: 2 }));
    render(<ComparisonPage projectId="project-1" />);
    fireEvent.click(await screen.findByRole("button", { name: /choose left photo/i }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    for (const [, init] of fetchMock.mock.calls) {
      expect(init).toMatchObject({ credentials: "include" });
    }
  });

  it("is opted into by every fetch call in the app source", () => {
    const sources = import.meta.glob(["../../**/*.{ts,tsx}", "!../../**/*.test.{ts,tsx}"], {
      query: "?raw",
      import: "default",
      eager: true,
    }) as Record<string, string>;
    const unscoped = Object.entries(sources).flatMap(([file, text]) =>
      [...text.matchAll(/\bfetch\(([^;]*?)\);/gs)]
        .filter((match) => !match[1].includes("withVisitor("))
        .map((match) => `${file}: fetch(${match[1].replace(/\s+/g, " ")})`),
    );

    expect(Object.keys(sources).length).toBeGreaterThan(10);
    expect(unscoped).toEqual([]);
  });
});
