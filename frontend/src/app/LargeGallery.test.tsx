import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { jsonResponse as response } from "../test/fixtures";
import { App } from "./App";

const fetchMock = vi.fn();
vi.stubGlobal("fetch", fetchMock);

beforeEach(() => {
  fetchMock.mockReset();
  window.localStorage.clear();
  window.history.replaceState({}, "", "/");
});

describe("server-configured gallery capacity (B-01)", () => {
  it("uses the server's limit instead of the 30-photo kiosk default", async () => {
    window.localStorage.setItem("selectiq.projectId", "project-1");
    fetchMock.mockResolvedValueOnce(
      response({
        projectId: "project-1",
        acceptedCount: 40,
        remainingCapacity: 260,
        maxGallerySize: 300,
        minGallerySize: 10,
        failures: [],
        prompt: null,
        target: null,
        analysisStatus: "idle",
        analysisTotal: 40,
        analysisCompleted: 0,
        analysisFailed: 0,
        analysisFailures: [],
      }),
    );
    render(<App />);
    expect(await screen.findByText("260 spaces remaining")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /01\s*Gallery/ }));
    const files = Array.from({ length: 270 }, (_, i) => new File(["x"], `p${i}.jpg`, { type: "image/jpeg" }));
    fireEvent.change(screen.getByLabelText("Choose files"), { target: { files } });

    expect(screen.getByText("260 files selected")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("this project holds 300 photos, so 10 were left out");
  });
});
