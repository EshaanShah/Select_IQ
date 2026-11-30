import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { jsonResponse as response } from "../../test/fixtures";
import type { Interpretation } from "../../shared/types";
import { InterpretationPanel } from "./InterpretationPanel";

const fetchMock = vi.fn();
vi.stubGlobal("fetch", fetchMock);

function interpretation(overrides: Partial<Interpretation> = {}): Interpretation {
  return {
    projectId: "project-1",
    status: "completed",
    provider: "groq",
    model: "qwen/qwen3.8-27b",
    summary: "Favor decisive action.",
    positiveDescriptors: ["an athlete in peak action"],
    negativeDescriptors: [],
    photoNotes: [],
    errorCode: null,
    errorMessage: null,
    rankingBasis: "guided",
    ranking: [
      { photoId: "p1", originalFilename: "dive.jpg", rank: 1, guidedScore: 0.2, briefRelevance: 0.3, explanation: null },
    ],
    reviewBatchesTotal: 0,
    reviewBatchesCompleted: 0,
    reviewBatchesFailed: 0,
    reviewBatches: [],
    ...overrides,
  };
}

beforeEach(() => fetchMock.mockReset());
afterEach(() => vi.useRealTimers());

describe("batched AI review states (B-01)", () => {
  it("shows batch progress while a large gallery is being reviewed", async () => {
    fetchMock.mockResolvedValueOnce(
      response(
        interpretation({
          status: "running",
          rankingBasis: "brief_relevance",
          reviewBatchesTotal: 9,
          reviewBatchesCompleted: 3,
          reviewBatchesFailed: 0,
        }),
      ),
    );

    render(<InterpretationPanel projectId="project-1" target={5} />);

    expect(await screen.findByText("Groq is reviewing photo batch 4 of 9…")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "AI review batches" })).toHaveAttribute(
      "aria-valuenow",
      "3",
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("keeps the single-request wording for galleries that fit one request", async () => {
    fetchMock.mockResolvedValueOnce(response(interpretation({ status: "running", rankingBasis: "brief_relevance" })));

    render(<InterpretationPanel projectId="project-1" target={5} />);

    expect(await screen.findByText("Interpreting your brief against the gallery…")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("labels a partial review, names the failed batch, and retries only that work", async () => {
    fetchMock.mockResolvedValueOnce(
      response(
        interpretation({
          status: "partial",
          errorCode: "batch_review_failed",
          errorMessage: "1 of 3 review batches failed.",
          reviewBatchesTotal: 3,
          reviewBatchesCompleted: 2,
          reviewBatchesFailed: 1,
          reviewBatches: [
            { index: 0, photoCount: 34, status: "completed", errorCode: null, errorMessage: null },
            { index: 1, photoCount: 33, status: "failed", errorCode: "rate_limited", errorMessage: "Groq is busy." },
            { index: 2, photoCount: 33, status: "completed", errorCode: null, errorMessage: null },
          ],
        }),
      ),
    );

    render(<InterpretationPanel projectId="project-1" target={5} />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Groq reviewed 2 of 3 photo batches");
    expect(alert).toHaveTextContent("notes are withheld");
    expect(screen.getByText("Batch 2 (33 photos): Groq is busy.")).toBeInTheDocument();
    expect(screen.getByText("Favor decisive action.")).toBeInTheDocument();
    expect(screen.queryByText(/Interpreted by/)).not.toBeInTheDocument();

    fetchMock
      .mockResolvedValueOnce(response({ projectId: "project-1", status: "queued" }, 202))
      .mockResolvedValueOnce(response(interpretation({ reviewBatchesTotal: 3, reviewBatchesCompleted: 3 })));
    fireEvent.click(screen.getByRole("button", { name: "Retry 1 failed batch" }));

    expect(await screen.findByText(/Interpreted by/)).toBeInTheDocument();
    expect(fetchMock.mock.calls[1][1]).toEqual({ method: "POST", credentials: "include" });
    expect(screen.getByText("Reviewed in 3 batches against one shared rubric.")).toBeInTheDocument();
  });

  it("polls until a running batched review settles", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fetchMock
      .mockResolvedValueOnce(
        response(interpretation({ status: "running", reviewBatchesTotal: 3, reviewBatchesCompleted: 1 })),
      )
      .mockResolvedValueOnce(response(interpretation({ reviewBatchesTotal: 3, reviewBatchesCompleted: 3 })));

    render(<InterpretationPanel projectId="project-1" target={5} />);
    expect(await screen.findByText("Groq is reviewing photo batch 2 of 3…")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1100);
    });

    expect(await screen.findByText(/Interpreted by/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
