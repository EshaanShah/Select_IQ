import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { jsonResponse as response } from "../../test/fixtures";

// B-15 (#44): the public demo serves page and API from one HTTPS origin behind a tunnel.
const fetchMock = vi.fn();
vi.stubGlobal("fetch", fetchMock);

function photo(name: string, megabytes: number): File {
  return new File([new Uint8Array(megabytes * 1024 * 1024)], name, { type: "image/jpeg" });
}

function imported(names: string[], acceptedCount: number) {
  return {
    accepted: names.map((name, index) => ({
      photoId: `${name}-id`,
      originalFilename: name,
      width: 10,
      height: 10,
      byteSize: index,
      state: "imported",
    })),
    rejected: [],
    batchAcceptedCount: names.length,
    batchRejectedCount: 0,
    acceptedCount,
    minGallerySize: 10,
    maxGallerySize: 30,
  };
}

function sentNames(call: unknown[]): string[] {
  const body = (call[1] as RequestInit).body as FormData;
  return body.getAll("files").map((file) => (file as File).name);
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.resetModules();
});

afterEach(() => vi.unstubAllEnvs());

describe("same-origin deployment", () => {
  it("calls the API on the page's own origin when the build sets an empty API URL", async () => {
    vi.stubEnv("VITE_SELECTIQ_API_URL", "");
    const { listProjects } = await import("./client");
    fetchMock.mockResolvedValueOnce(response([]));

    await listProjects();

    expect(fetchMock).toHaveBeenCalledWith("/projects", expect.objectContaining({ credentials: "include" }));
  });

  it("gives a phone-friendly message when the public server cannot be reached", async () => {
    vi.stubEnv("VITE_SELECTIQ_API_URL", "");
    const { listProjects } = await import("./client");
    fetchMock.mockRejectedValueOnce(new TypeError("Load failed"));

    await expect(listProjects()).rejects.toThrow(
      "SelectIQ cannot reach its server. Check your connection and try again.",
    );
  });
});

describe("uploading a phone-sized gallery", () => {
  it("sends 20 phone photos in batches so no request exceeds the tunnel's size limit", async () => {
    const { uploadPhotos } = await import("./client");
    const files = Array.from({ length: 20 }, (_, index) => photo(`IMG_${index}.jpg`, 5));
    fetchMock
      .mockResolvedValueOnce(response(imported(files.slice(0, 8).map((f) => f.name), 8)))
      .mockResolvedValueOnce(response(imported(files.slice(8, 16).map((f) => f.name), 16)))
      .mockResolvedValueOnce(response(imported(files.slice(16).map((f) => f.name), 20)));

    const result = await uploadPhotos("project-1", files);

    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls.map(sentNames)).toEqual([
      files.slice(0, 8).map((f) => f.name),
      files.slice(8, 16).map((f) => f.name),
      files.slice(16).map((f) => f.name),
    ]);
    expect(result.accepted).toHaveLength(20);
    expect(result.batchAcceptedCount).toBe(20);
    expect(result.acceptedCount).toBe(20);
    expect(result.maxGallerySize).toBe(30);
  });

  it("starts a new batch before a request would pass 40 MB", async () => {
    const { uploadPhotos } = await import("./client");
    const files = [photo("a.jpg", 15), photo("b.jpg", 15), photo("c.jpg", 15), photo("d.jpg", 5)];
    fetchMock
      .mockResolvedValueOnce(response(imported(["a.jpg", "b.jpg"], 2)))
      .mockResolvedValueOnce(response(imported(["c.jpg", "d.jpg"], 4)));

    await uploadPhotos("project-1", files);

    expect(fetchMock.mock.calls.map(sentNames)).toEqual([["a.jpg", "b.jpg"], ["c.jpg", "d.jpg"]]);
  });

  it("keeps a small gallery in one request", async () => {
    const { uploadPhotos } = await import("./client");
    const files = Array.from({ length: 15 }, (_, index) => photo(`IMG_${index}.jpg`, 1));
    fetchMock.mockResolvedValueOnce(response(imported(files.map((f) => f.name), 15)));

    await uploadPhotos("project-1", files);

    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("combines rejected files from every batch", async () => {
    const { uploadPhotos } = await import("./client");
    const files = Array.from({ length: 10 }, (_, index) => photo(`IMG_${index}.jpg`, 5));
    fetchMock
      .mockResolvedValueOnce(
        response({
          ...imported(files.slice(1, 8).map((f) => f.name), 7),
          rejected: [{ filename: "IMG_0.jpg", code: "corrupt", message: "Could not be read." }],
          batchRejectedCount: 1,
        }),
      )
      .mockResolvedValueOnce(
        response({
          ...imported(["IMG_8.jpg"], 8),
          rejected: [{ filename: "IMG_9.jpg", code: "duplicate", message: "Already imported." }],
          batchRejectedCount: 1,
        }),
      );

    const result = await uploadPhotos("project-1", files);

    expect(result.rejected.map((item) => item.filename)).toEqual(["IMG_0.jpg", "IMG_9.jpg"]);
    expect(result.batchRejectedCount).toBe(2);
    expect(result.batchAcceptedCount).toBe(8);
  });
});
