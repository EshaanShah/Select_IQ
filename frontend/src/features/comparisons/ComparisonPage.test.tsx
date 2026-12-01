import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ComparisonPage } from "./ComparisonPage";

const fetchMock = vi.fn();
vi.stubGlobal("fetch", fetchMock);

const firstPair = {
  projectId: "project-1",
  sequence: 1,
  budget: 5,
  completed: false,
  photoA: {
    photoId: "photo-a",
    originalFilename: "candid-reaction.jpg",
    imageUrl: "/projects/project-1/photos/photo-a/content",
  },
  photoB: {
    photoId: "photo-b",
    originalFilename: "formal-portrait.jpg",
    imageUrl: "/projects/project-1/photos/photo-b/content",
  },
};

describe("pairwise feedback", () => {
  beforeEach(() => fetchMock.mockReset());

  it("renders exactly two current comparison photos and progress", async () => {
    fetchMock.mockResolvedValueOnce(response(firstPair));

    render(<ComparisonPage projectId="project-1" />);

    const images = await screen.findAllByRole("img");
    expect(images).toHaveLength(2);
    expect(images[0]).toHaveAttribute("alt", "Left photo");
    expect(images[1]).toHaveAttribute("alt", "Right photo");
    expect(screen.queryByText(/candid-reaction|formal-portrait/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /choose left photo/i })).toContainElement(images[0]);
    expect(screen.getByRole("button", { name: /choose right photo/i })).toContainElement(images[1]);
    expect(screen.getByRole("list", { name: /comparison progress/i }).children).toHaveLength(5);
    expect(screen.getByText(/choice 1 of 5/i)).toBeInTheDocument();
  });

  it("submits the selected winner and advances to the next pair", async () => {
    const secondPair = {
      ...firstPair,
      sequence: 2,
      photoA: {
        photoId: "photo-c",
        originalFilename: "celebration.jpg",
        imageUrl: "/projects/project-1/photos/photo-c/content",
      },
      photoB: {
        photoId: "photo-d",
        originalFilename: "quiet-moment.jpg",
        imageUrl: "/projects/project-1/photos/photo-d/content",
      },
    };
    fetchMock
      .mockResolvedValueOnce(response(firstPair))
      .mockResolvedValueOnce(
        response({
          projectId: "project-1",
          winnerId: "photo-a",
          loserId: "photo-b",
          sequence: 1,
          completedCount: 1,
          budget: 5,
        }, 201),
      )
      .mockResolvedValueOnce(response(secondPair));
    render(<ComparisonPage projectId="project-1" />);
    await screen.findByAltText("Left photo");

    fireEvent.click(screen.getByRole("button", { name: /choose left photo/i }));

    await waitFor(() => expect(screen.getByAltText("Left photo")).toBeInTheDocument());
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://localhost:8000/projects/project-1/comparisons",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          photoAId: "photo-a",
          photoBId: "photo-b",
          winnerId: "photo-a",
        }),
      }),
    );
    expect(screen.getByText(/choice 2 of 5/i)).toBeInTheDocument();
  });

  it("supports keyboard selection for visual culling", async () => {
    fetchMock
      .mockResolvedValueOnce(response(firstPair))
      .mockResolvedValueOnce(response({ winnerId: "photo-b" }, 201))
      .mockResolvedValueOnce(
        response({ ...firstPair, sequence: 6, completed: true, photoA: null, photoB: null }),
      );
    render(<ComparisonPage projectId="project-1" />);
    await screen.findByAltText("Right photo");

    fireEvent.keyDown(window, { key: "ArrowRight" });

    await waitFor(() => expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://localhost:8000/projects/project-1/comparisons",
      expect.objectContaining({ body: expect.stringContaining('"winnerId":"photo-b"') }),
    ));
  });

  it("shows a completed state after the fifth saved choice", async () => {
    const finalPair = { ...firstPair, sequence: 5 };
    fetchMock
      .mockResolvedValueOnce(response(finalPair))
      .mockResolvedValueOnce(
        response({
          projectId: "project-1",
          winnerId: "photo-b",
          loserId: "photo-a",
          sequence: 5,
          completedCount: 5,
          budget: 5,
        }, 201),
      )
      .mockResolvedValueOnce(
        response({
          projectId: "project-1",
          sequence: 6,
          budget: 5,
          completed: true,
          photoA: null,
          photoB: null,
        }),
      );
    render(<ComparisonPage projectId="project-1" />);
    await screen.findByAltText("Right photo");

    fireEvent.click(screen.getByRole("button", { name: /choose right photo/i }));

    expect(await screen.findByText(/comparison session complete/i)).toBeInTheDocument();
    expect(screen.getByText(/5 of 5 choices complete/i)).toBeInTheDocument();
    expect(screen.queryAllByRole("img")).toHaveLength(0);
  });

  it("shows an informative error when the next pair cannot be loaded", async () => {
    fetchMock.mockResolvedValueOnce(response({ detail: "The comparison could not be loaded." }, 500));

    render(<ComparisonPage projectId="project-1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent(/comparison could not be loaded/i);
  });

  it("keeps the current pair visible and reports an error when saving fails", async () => {
    fetchMock
      .mockResolvedValueOnce(response(firstPair))
      .mockResolvedValueOnce(response({ detail: "The choice could not be saved." }, 500));
    render(<ComparisonPage projectId="project-1" />);
    await screen.findByAltText("Left photo");

    fireEvent.click(screen.getByRole("button", { name: /choose left photo/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/choice could not be saved/i);
    expect(screen.getByAltText("Left photo")).toBeInTheDocument();
    expect(screen.getByAltText("Right photo")).toBeInTheDocument();
    expect(screen.getByText(/choice 1 of 5/i)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("prevents duplicate submissions while a choice is being saved", async () => {
    const pendingSave = deferred<Response>();
    fetchMock
      .mockResolvedValueOnce(response(firstPair))
      .mockReturnValueOnce(pendingSave.promise);
    render(<ComparisonPage projectId="project-1" />);
    await screen.findByAltText("Left photo");
    const winnerButton = screen.getByRole("button", { name: /choose left photo/i });

    fireEvent.click(winnerButton);
    fireEvent.click(winnerButton);

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(winnerButton).toBeDisabled();
    expect(winnerButton).toHaveClass("selected");
  });

  it("chooses a photo with a horizontal swipe and ignores a short drag", async () => {
    fetchMock
      .mockResolvedValueOnce(response(firstPair))
      .mockResolvedValueOnce(response({ winnerId: "photo-b" }, 201))
      .mockResolvedValueOnce(response({ ...firstPair, sequence: 2 }));
    render(<ComparisonPage projectId="project-1" />);
    const chooser = await screen.findByRole("group", { name: /choose the stronger photograph/i });

    fireEvent(chooser, new MouseEvent("pointerdown", { bubbles: true, clientX: 200 }));
    fireEvent(chooser, new MouseEvent("pointerup", { bubbles: true, clientX: 180 }));
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fireEvent(chooser, new MouseEvent("pointerdown", { bubbles: true, clientX: 220 }));
    fireEvent(chooser, new MouseEvent("pointerup", { bubbles: true, clientX: 80 }));
    await waitFor(() => expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://localhost:8000/projects/project-1/comparisons",
      expect.objectContaining({ body: expect.stringContaining('"winnerId":"photo-b"') }),
    ));
  });

  it("announces the selected side without exposing a camera filename", async () => {
    const pendingSave = deferred<Response>();
    fetchMock.mockResolvedValueOnce(response(firstPair)).mockReturnValueOnce(pendingSave.promise);
    render(<ComparisonPage projectId="project-1" />);

    fireEvent.click(await screen.findByRole("button", { name: /choose left photo/i }));

    expect(screen.getByRole("status")).toHaveTextContent("Left photo selected");
    expect(screen.getByRole("status")).not.toHaveTextContent(/candid-reaction\.jpg/i);
  });
});

function response(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

describe("pairwise feedback progress", () => {
  beforeEach(() => fetchMock.mockReset());

  it("reports saved-choice progress to its parent", async () => {
    const onProgress = vi.fn();
    fetchMock.mockResolvedValueOnce(response({ ...firstPair, sequence: 3 }));

    render(<ComparisonPage projectId="project-1" onProgress={onProgress} />);

    await waitFor(() => expect(onProgress).toHaveBeenCalledWith({ completed: 2, budget: 5, done: false }));
  });

  it("reports completion once the budget is spent", async () => {
    const onProgress = vi.fn();
    fetchMock.mockResolvedValueOnce(
      response({ ...firstPair, sequence: 6, completed: true, photoA: null, photoB: null }),
    );

    render(<ComparisonPage projectId="project-1" onProgress={onProgress} />);

    await waitFor(() => expect(onProgress).toHaveBeenCalledWith({ completed: 5, budget: 5, done: true }));
  });
});
