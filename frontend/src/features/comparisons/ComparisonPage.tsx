import { useEffect, useRef, useState } from "react";

import { withVisitor } from "../../shared/api/client";

const apiBaseUrl = import.meta.env.VITE_SELECTIQ_API_URL ?? "http://localhost:8000";

type ComparisonPhoto = {
  photoId: string;
  originalFilename: string;
  imageUrl: string;
};

type NextComparison = {
  projectId: string;
  sequence: number;
  budget: number;
  completed: boolean;
  photoA: ComparisonPhoto | null;
  photoB: ComparisonPhoto | null;
};

export type ComparisonProgress = { completed: number; budget: number; done: boolean };

type ComparisonPageProps = {
  projectId: string;
  onProgress?: (progress: ComparisonProgress) => void;
};

export function ComparisonPage({ projectId, onProgress }: ComparisonPageProps) {
  const [comparison, setComparison] = useState<NextComparison | null>(null);

  useEffect(() => {
    if (!comparison || !onProgress) return;
    onProgress({
      completed: comparison.completed ? comparison.budget : comparison.sequence - 1,
      budget: comparison.budget,
      done: comparison.completed,
    });
  }, [comparison, onProgress]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const swipeStart = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadNext(projectId)
      .then((result) => {
        if (!cancelled) setComparison(result);
      })
      .catch((reason) => {
        if (!cancelled) setError(errorMessage(reason, "The comparison could not be loaded."));
      });
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  async function choose(winnerId: string, side?: "Left" | "Right") {
    if (saving || !comparison?.photoA || !comparison.photoB) return;
    setSaving(true);
    setSelectedId(winnerId);
    setAnnouncement(`${side ?? (winnerId === comparison.photoA.photoId ? "Left" : "Right")} photo selected`);
    setError(null);
    try {
      await request(`/projects/${projectId}/comparisons`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          photoAId: comparison.photoA.photoId,
          photoBId: comparison.photoB.photoId,
          winnerId,
        }),
      });
      setComparison(await loadNext(projectId));
      setSelectedId(null);
    } catch (reason) {
      setError(errorMessage(reason, "The choice could not be saved."));
      setSelectedId(null);
    } finally {
      setSaving(false);
    }
  }

  useEffect(() => {
    if (!comparison?.photoA || !comparison.photoB || saving) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "ArrowLeft") void choose(comparison.photoA!.photoId, "Left");
      if (event.key === "ArrowRight") void choose(comparison.photoB!.photoId, "Right");
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [comparison, saving]);

  if (comparison?.completed) {
    return (
      <section className="comparison-card" aria-live="polite">
        <p className="section-kicker">04 · Refine</p>
        <h2>Comparison session complete</h2>
        <p>{comparison.budget} of {comparison.budget} choices complete</p>
      </section>
    );
  }

  return (
    <section className="comparison-card" aria-labelledby="comparison-title">
      <p className="section-kicker">04 · Refine</p>
      <h2 id="comparison-title">Choose the stronger photograph</h2>
      {comparison && (
        <>
          <p>Choice {comparison.sequence} of {comparison.budget}</p>
          <ol className="comparison-progress" aria-label="Comparison progress">
            {Array.from({ length: comparison.budget }, (_, index) => {
              const step = index + 1;
              const state = step < comparison.sequence ? "complete" : step === comparison.sequence ? "current" : "upcoming";
              return <li key={step} className={state} aria-label={`Choice ${step}: ${state}`} />;
            })}
          </ol>
        </>
      )}
      <p className="comparison-hint">Tap a photo, swipe toward it, or use the left and right arrow keys.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <p className="sr-only" role="status" aria-live="polite">{announcement}</p>
      {comparison?.photoA && comparison.photoB && (
        <div
          className="comparison-grid"
          role="group"
          aria-labelledby="comparison-title"
          onPointerDown={(event) => {
            swipeStart.current = Number.isFinite(event.clientX) ? event.clientX : null;
          }}
          onPointerUp={(event) => {
            if (swipeStart.current === null || saving) return;
            const distance = event.clientX - swipeStart.current;
            swipeStart.current = null;
            if (Math.abs(distance) < 72) return;
            if (distance > 0) void choose(comparison.photoA!.photoId, "Left");
            else void choose(comparison.photoB!.photoId, "Right");
          }}
        >
          {([
            { photo: comparison.photoA, side: "Left" as const },
            { photo: comparison.photoB, side: "Right" as const },
          ]).map(({ photo, side }) => (
            <button
              className={`comparison-choice${selectedId === photo.photoId ? " selected" : ""}`}
              key={photo.photoId}
              type="button"
              disabled={saving}
              onClick={() => choose(photo.photoId, side)}
              aria-label={`Choose ${side.toLowerCase()} photo`}
            >
              <img
                src={`${apiBaseUrl}${photo.imageUrl}`}
                alt={`${side} photo`}
                draggable={false}
              />
              <span>{side}</span>
            </button>
          ))}
        </div>
      )}
    </section>
  );
}

async function loadNext(projectId: string): Promise<NextComparison> {
  return request<NextComparison>(`/projects/${projectId}/comparisons/next`);
}

async function request<T = unknown>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${apiBaseUrl}${path}`, withVisitor(init));
  const payload = (await response.json()) as T & { detail?: string };
  if (!response.ok) throw new Error(payload.detail ?? "The SelectIQ request failed.");
  return payload;
}

function errorMessage(reason: unknown, fallback: string): string {
  return reason instanceof Error ? reason.message : fallback;
}
