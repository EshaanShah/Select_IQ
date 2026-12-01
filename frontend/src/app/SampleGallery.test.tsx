import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { App } from "./App";

afterEach(() => vi.unstubAllGlobals());

it("keeps a pending file and permits a retry when importing a sample fails", async () => {
  const sample = { id: "kams-game", name: "Kams Game", photoCount: 40, target: 8 };
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(Response.json([sample]))
    .mockResolvedValueOnce(Response.json({ detail: "The sample could not be imported." }, { status: 503 }));
  vi.stubGlobal("fetch", fetchMock);
  window.history.replaceState({}, "", "/");
  window.localStorage.clear();
  render(<App />);
  fireEvent.change(screen.getByLabelText("Choose files"), {
    target: { files: [new File(["jpeg"], "pending.jpg", { type: "image/jpeg" })] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Try a sample gallery" }));
  fireEvent.click(await screen.findByRole("button", { name: /Kams Game/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("The sample could not be imported.");
  expect(screen.getByRole("button", { name: /Kams Game/ })).toBeEnabled();
  expect(screen.getByText("1 files selected")).toBeInTheDocument();
  expect(window.location.pathname).toBe("/");
  expect(window.localStorage.getItem("selectiq.projectId")).toBeNull();
});
