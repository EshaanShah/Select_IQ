import { describe, expect, it } from "vitest";

import { briefProblem, maxBriefLength, selectUploadableFiles } from "./validation";

describe("creative brief rules (mirror the backend)", () => {
  it.each([
    ["", /blank/],
    ["  ", /blank/],
    ["ok", /too short/],
    ["!!!!", /must contain words/],
    ["2024 12", /must contain words/],
    ["ddddddddddd", /repeats a single character/],
    ["D d D", /repeats a single character/],
    ["x".repeat(maxBriefLength + 1), /too long/],
  ])("rejects %j", (brief, message) => {
    expect(briefProblem(brief)).toMatch(message);
  });

  it("counts emoji the way the server does", () => {
    expect(briefProblem("🎉".repeat(maxBriefLength - 4) + " joy")).toBeNull();
  });

  it.each(["Joy", "結婚式の笑顔", "Top 10 dunks", `  ${"a".repeat(maxBriefLength - 1)}b  `])(
    "accepts %j",
    (brief) => {
      expect(briefProblem(brief)).toBeNull();
    },
  );
});

describe("upload selection", () => {
  const file = (name: string) => new File(["x"], name, { type: "image/jpeg" });

  it("keeps visible JPEGs only", () => {
    const chosen = [file("a.jpg"), file("b.JPEG"), file(".DS_Store"), file("._a.jpg"), file("raw.CR3")];
    const result = selectUploadableFiles(chosen, 30);
    expect(result.files.map((item) => item.name)).toEqual(["a.jpg", "b.JPEG"]);
    expect(result.skippedNonJpeg).toBe(3);
    expect(result.skippedOverCapacity).toBe(0);
  });

  it("trims the batch to the remaining capacity before upload", () => {
    const chosen = Array.from({ length: 560 }, (_, index) => file(`p${index}.jpg`));
    const result = selectUploadableFiles(chosen, 30);
    expect(result.files).toHaveLength(30);
    expect(result.files[0].name).toBe("p0.jpg");
    expect(result.skippedOverCapacity).toBe(530);
  });

  it("selects nothing when the project is full", () => {
    expect(selectUploadableFiles([file("a.jpg")], 0).files).toEqual([]);
  });
});
