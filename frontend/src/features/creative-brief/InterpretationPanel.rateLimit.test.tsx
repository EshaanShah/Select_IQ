import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { jsonResponse as response } from "../../test/fixtures";
import type { Interpretation } from "../../shared/types";
import { InterpretationPanel } from "./InterpretationPanel";

// B-12 (#41): while Groq's per-minute limit is being waited out, say so instead of
// looking stuck.
const fetchMock = vi.fn();
vi.stubGlobal("fetch", fetchMock);

function running(overrides: Partial<Interpretation>): Interpretation {
  return {
    projectId: "project-1",
    status: "running",
    provider: null,
    model: null,
    summary: null,
    positiveDescriptors: [],
    negativeDescriptors: [],
    photoNotes: [],
    errorCode: null,
    errorMessage: null,
    rankingBasis: "brief_relevance",
    ranking: [],
    reviewBatchesTotal: 0,
    reviewBatchesCompleted: 0,
    reviewBatchesFailed: 0,
    reviewBatches: [],
    rateLimitWaitSeconds: null,
    ...overrides,
  };
}

beforeEach(() => fetchMock.mockReset());

describe("waiting for Groq's rate limit (B-12)", () => {
  it("explains the wait during a batched review and keeps the batch progress", async () => {
    fetchMock.mockResolvedValue(
      response(running({ reviewBatchesTotal: 3, reviewBatchesCompleted: 1, rateLimitWaitSeconds: 42 })),
    );

    render(<InterpretationPanel projectId="project-1" target={5} />);

    expect(
      await screen.findByText("Waiting for Groq's rate limit (about 42 s) before photo batch 2 of 3…"),
    ).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "AI review batches" })).toHaveAttribute("aria-valuenow", "1");
    expect(screen.queryByText(/Groq is reviewing photo batch/)).not.toBeInTheDocument();
  });

  it("explains the wait for a gallery that fits one request", async () => {
    fetchMock.mockResolvedValue(response(running({ rateLimitWaitSeconds: 15 })));

    render(<InterpretationPanel projectId="project-1" target={5} />);

    expect(await screen.findByText("Waiting for Groq's rate limit (about 15 s)…")).toBeInTheDocument();
    expect(screen.queryByText("Interpreting your brief against the gallery…")).not.toBeInTheDocument();
  });

  it("shows the normal progress when no wait is reported", async () => {
    fetchMock.mockResolvedValue(response(running({ reviewBatchesTotal: 3, reviewBatchesCompleted: 1 })));

    render(<InterpretationPanel projectId="project-1" target={5} />);

    expect(await screen.findByText("Groq is reviewing photo batch 2 of 3…")).toBeInTheDocument();
    expect(screen.queryByText(/rate limit/)).not.toBeInTheDocument();
  });
});
