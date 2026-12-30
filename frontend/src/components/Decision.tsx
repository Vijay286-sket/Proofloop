"use client";

import React, { useState } from "react";
import { Button, INPUT, Note } from "@/components/ui";
import { messageOf, useApi } from "@/lib/data";
import { useSession } from "@/lib/session";
import { when } from "@/lib/text";

interface Recorded {
  id: string;
  decision: "approved" | "rejected";
  note: string | null;
  created_at: string;
}

/** What people decided about a report. The recommendation itself never changes. */
export function Decision({ assessmentId }: { assessmentId: string }) {
  const { request, project } = useSession();
  const past = useApi<Recorded[]>(`/release-assessments/${assessmentId}/decisions`);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mayDecide = project?.role === "admin" || project?.role === "stakeholder";
  const latest = past.data?.[0];

  const decide = async (decision: Recorded["decision"]) => {
    setBusy(true);
    setError(null);
    try {
      await request(`/release-assessments/${assessmentId}/decisions`, {
        method: "POST",
        body: { decision, note: note.trim() || null },
      });
      setNote("");
      past.reload();
    } catch (err) {
      setError(messageOf(err));
    }
    setBusy(false);
  };

  return (
    <div className="space-y-2">
      {latest ? (
        <p>
          <span className={`font-medium ${latest.decision === "approved" ? "text-ok" : "text-bad"}`}>
            {latest.decision === "approved" ? "Approved" : "Rejected"}
          </span>{" "}
          <span className="text-muted">{when(latest.created_at)}</span>
          {latest.note && <span className="block break-words">{latest.note}</span>}
        </p>
      ) : (
        <p className="text-muted">No decision yet</p>
      )}
      {mayDecide && (
        <details>
          <summary className="text-muted">Decide</summary>
          <input
            aria-label="Reason"
            className={`${INPUT} my-2`}
            placeholder="Reason"
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="flex gap-2">
            <Button disabled={busy} onClick={() => void decide("approved")}>
              Approve
            </Button>
            <Button disabled={busy} onClick={() => void decide("rejected")}>
              Reject
            </Button>
          </div>
          {error && <Note tone="bad">{error}</Note>}
        </details>
      )}
    </div>
  );
}
