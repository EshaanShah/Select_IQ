import { useEffect, useState } from "react";

import {
  downloadExport,
  generateProposal,
  getProposal,
  removeFromSelection,
  restoreToSelection,
} from "../../shared/api/client";
import type { Proposal, ProposalProvenance, ProvenanceKind } from "../../shared/types";
import { ReviewGrid } from "./ReviewGrid";

type ProposalPanelProps = {
  projectId: string;
  savedTarget: number | null;
  onProposal?: (proposal: Proposal) => void;
};

export function ProposalPanel({ projectId, savedTarget, onProposal }: ProposalPanelProps) {
  const [proposal, setProposal] = useState<Proposal | null>(null);

  useEffect(() => {
    if (proposal && onProposal) onProposal(proposal);
  }, [proposal, onProposal]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [pendingPhotoId, setPendingPhotoId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportMessage, setExportMessage] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getProposal(projectId)
      .then((existing) => {
        if (!cancelled && existing) setProposal(existing);
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(messageFrom(reason, "The saved proposal could not be loaded."));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  async function generate() {
    setBusy(true);
    setError(null);
    try {
      setProposal(await generateProposal(projectId));
    } catch (reason) {
      setError(messageFrom(reason, "The proposal could not be generated."));
    } finally {
      setBusy(false);
    }
  }

  async function exportSelection() {
    setExporting(true);
    setExportError(null);
    setExportMessage(null);
    try {
      const filename = await downloadExport(projectId);
      setExportMessage(`Saved ${filename} to your downloads.`);
    } catch (reason) {
      setExportError(messageFrom(reason, "The CSV could not be exported. Try again."));
    } finally {
      setExporting(false);
    }
  }

  async function review(photoId: string, action: typeof removeFromSelection) {
    setPendingPhotoId(photoId);
    setError(null);
    try {
      setProposal(await action(projectId, photoId));
    } catch (reason) {
      setError(messageFrom(reason, "The selection could not be updated."));
    } finally {
      setPendingPhotoId(null);
    }
  }

  return (
    <section className="upload-card proposal" aria-labelledby="proposal-title">
      <div className="card-heading">
        <div>
          <p className="section-kicker">05 · Review and export</p>
          <h2 id="proposal-title">Generate a proposal</h2>
          <p>SelectIQ ranks every accepted photograph and proposes exactly your target count.</p>
        </div>
      </div>

      <div className="target-row">
        <p className="target-summary">
          {savedTarget === null
            ? "Save your creative brief and target above to generate a proposal."
            : `Target: ${savedTarget} ${savedTarget === 1 ? "photograph" : "photographs"}, from your saved brief.`}
        </p>
        <button
          className="submit"
          type="button"
          onClick={generate}
          disabled={busy || loading || savedTarget === null}
        >
          {busy ? "Generating…" : "Generate proposal"}
        </button>
      </div>
      {proposal && savedTarget !== null && proposal.targetCount !== savedTarget && (
        <p className="hint">
          Your saved target is now {savedTarget}. Generate again to update this proposal.
        </p>
      )}
      {error && <p className="error" role="alert">{error}</p>}

      {proposal && (
        <>
          <ProvenanceNote provenance={proposal.provenance} />
          {proposal.provenance.excludedPhotoCount > 0 && (
            <p className="hint">
              {proposal.provenance.excludedPhotoCount} photographs that failed analysis were not
              considered.
            </p>
          )}
          <div className="selection">
            <span>Proposal version {proposal.version}</span>
            <span>
              {proposal.selectedCount} of {proposal.targetCount} selected
            </span>
          </div>
          <ReviewGrid
            projectId={projectId}
            recommendations={proposal.recommendations}
            pendingPhotoId={pendingPhotoId}
            onRemove={(photoId) => review(photoId, removeFromSelection)}
            onRestore={(photoId) => review(photoId, restoreToSelection)}
          />
          <div className="export-row">
            <p>
              Removed photos are not replaced. The CSV lists each remaining photo's ID and original
              filename.
            </p>
            <button
              className="submit export"
              type="button"
              onClick={exportSelection}
              disabled={exporting}
            >
              {exporting
                ? "Exporting…"
                : `Export CSV (${proposal.selectedCount} ${proposal.selectedCount === 1 ? "photo" : "photos"})`}
            </button>
          </div>
          {exportMessage && <p className="success" role="status">{exportMessage}</p>}
          {exportError && <p className="error" role="alert">{exportError}</p>}
        </>
      )}
    </section>
  );
}

const provenanceHeadings: Record<ProvenanceKind, string> = {
  ai_informed: "AI-informed proposal",
  partial_ai: "Partially AI-informed",
  test_signals: "Test signals, not AI",
};

function ProvenanceNote({ provenance }: { provenance: ProposalProvenance }) {
  const choices = provenance.comparisonsUsed;
  return (
    <div role="note" className={`provenance ${provenance.kind}`}>
      <strong>{provenanceHeadings[provenance.kind]}</strong>
      <span>{provenance.label}</span>
      <small>
        Based on {choices} saved {choices === 1 ? "choice" : "choices"}.
      </small>
    </div>
  );
}

function messageFrom(reason: unknown, fallback: string): string {
  return reason instanceof Error ? reason.message : fallback;
}
