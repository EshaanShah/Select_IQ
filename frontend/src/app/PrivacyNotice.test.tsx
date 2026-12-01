import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";

// B-15 (#44): visitors upload their own photos to a shared server at the showcase, so the
// import screen says where the photos go before anything is uploaded.
const fetchMock = vi.fn();
vi.stubGlobal("fetch", fetchMock);

afterEach(() => vi.unstubAllEnvs());

beforeEach(() => {
  fetchMock.mockReset();
  window.localStorage.clear();
  window.history.replaceState({}, "", "/");
});

describe("privacy notice on the import screen", () => {
  it("explains server storage and what is sent to Groq before any upload", () => {
    render(<App />);

    const upload = screen.getByRole("region", { name: "Choose photographs" });
    const notice = within(upload).getByRole("note", { name: "Where your photos go" });
    expect(notice).toHaveTextContent("stored on the SelectIQ server");
    expect(notice).toHaveTextContent("until you delete the cull");
    expect(notice).toHaveTextContent("low-resolution contact sheets");
    expect(notice).toHaveTextContent("sent to Groq");
    expect(notice).toHaveTextContent("Original files are never sent");
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("the workspace badge", () => {
  it("says local workspace when the API runs on this computer", async () => {
    vi.resetModules();
    const { App: LocalApp } = await import("./App");

    render(<LocalApp />);

    expect(screen.getByText("Private local workspace")).toBeInTheDocument();
  });

  it("does not claim a local workspace on the public demo server", async () => {
    vi.stubEnv("VITE_SELECTIQ_API_URL", "");
    vi.resetModules();
    const { App: PublicApp } = await import("./App");

    render(<PublicApp />);

    expect(screen.queryByText("Private local workspace")).not.toBeInTheDocument();
    expect(screen.getByText("Private to this browser")).toBeInTheDocument();
  });
});
