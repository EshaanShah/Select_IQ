import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { jsonResponse as response, proposalFixture, provenanceFixture } from "../../test/fixtures";
import { ProposalPanel } from "./ProposalPanel";

// B-23c (#58): the proposal is made automatically when the review opens; a button appears
// only when something needs the visitor (a failure to retry, or a changed target).
const fetchMock = vi.fn();
vi.stubGlobal("fetch", fetchMock);

const generated = () =>
  fetchMock.mock.calls.filter(([url, init]) => String(url).endsWith("/recommendations") && init?.method === "POST");

beforeEach(() => fetchMock.mockReset());

describe("the proposal is made automatically", () => {
  it("generates the proposal when the review opens without one", async () => {
    fetchMock
      .mockResolvedValueOnce(response({ detail: "No proposal yet." }, 404))
      .mockResolvedValueOnce(response(proposalFixture(), 201));

    render(<ProposalPanel projectId="project-1" savedTarget={5} />);

    expect(await screen.findByText("5 of 5 selected")).toBeInTheDocument();
    expect(generated()).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /Generate|Update|Try again/ })).not.toBeInTheDocument();
  });

  it("keeps an existing proposal, with the visitor's removals, instead of replacing it", async () => {
    fetchMock.mockResolvedValueOnce(response(proposalFixture({ selectedCount: 4, removedCount: 1 })));

    render(<ProposalPanel projectId="project-1" savedTarget={5} comparisonsCompleted={5} />);

    expect(await screen.findByText("4 of 5 selected")).toBeInTheDocument();
    expect(generated()).toHaveLength(0);
  });

  it("remakes a proposal that was made before the latest comparison choices", async () => {
    fetchMock
      .mockResolvedValueOnce(response(proposalFixture({ provenance: provenanceFixture({ comparisonsUsed: 2 }) })))
      .mockResolvedValueOnce(response(proposalFixture({ version: 2 }), 201));

    render(<ProposalPanel projectId="project-1" savedTarget={5} comparisonsCompleted={5} />);

    await waitFor(() => expect(generated()).toHaveLength(1));
  });

  it("remakes a stale proposal when restored comparison progress arrives", async () => {
    const stale = proposalFixture({ provenance: provenanceFixture({ comparisonsUsed: 2 }) });
    fetchMock
      .mockResolvedValueOnce(response(stale))
      .mockResolvedValueOnce(response(stale))
      .mockResolvedValueOnce(response(proposalFixture({ version: 2 }), 201));

    const view = render(<ProposalPanel projectId="project-1" savedTarget={5} />);
    expect(await screen.findByText("5 of 5 selected")).toBeInTheDocument();

    view.rerender(<ProposalPanel projectId="project-1" savedTarget={5} comparisonsCompleted={5} />);

    await waitFor(() => expect(generated()).toHaveLength(1));
  });

  it("offers to try again when the proposal could not be made", async () => {
    fetchMock
      .mockResolvedValueOnce(response({ detail: "No proposal yet." }, 404))
      .mockResolvedValueOnce(response({ detail: "Analysis is not complete." }, 409))
      .mockResolvedValueOnce(response({ detail: "No proposal yet." }, 404))
      .mockResolvedValueOnce(response(proposalFixture(), 201));
    render(<ProposalPanel projectId="project-1" savedTarget={5} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Analysis is not complete.");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("5 of 5 selected")).toBeInTheDocument();
    expect(generated()).toHaveLength(2);
  });

  it("offers to try again when the saved proposal could not be loaded", async () => {
    fetchMock
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(response({ detail: "No proposal yet." }, 404))
      .mockResolvedValueOnce(response(proposalFixture(), 201));

    render(<ProposalPanel projectId="project-1" savedTarget={5} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("cannot reach its local API");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("5 of 5 selected")).toBeInTheDocument();
    expect(generated()).toHaveLength(1);
  });

  it("offers an update when the saved target changed after the proposal", async () => {
    fetchMock
      .mockResolvedValueOnce(response(proposalFixture()))
      .mockResolvedValueOnce(response(proposalFixture({ targetCount: 3, selectedCount: 3 }), 201));
    render(<ProposalPanel projectId="project-1" savedTarget={3} />);

    fireEvent.click(await screen.findByRole("button", { name: "Update proposal" }));

    expect(await screen.findByText("3 of 3 selected")).toBeInTheDocument();
    expect(generated()).toHaveLength(1);
  });
});
