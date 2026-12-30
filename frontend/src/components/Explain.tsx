"use client";

import React, { useState } from "react";
import { useModel } from "@/components/ModelNote";
import { Button, Note } from "@/components/ui";
import { messageOf, useLoad } from "@/lib/data";
import { useSession } from "@/lib/session";

interface Explanation {
  content: {
    summary: string;
    causes: Array<{ explanation: string; event_numbers: number[]; documents: string[] }>;
    suggestions: string[];
    unsupported_claims_dropped: number;
  };
  model_name: string;
}

/** A model's explanation of a failed trial, with the steps it rests on. */
export function Explain({ trialId }: { trialId: string }) {
  const { request, canEdit } = useSession();
  const model = useModel();
  // No earlier explanation is an ordinary answer, not an error.
  const saved = useLoad(`analysis of ${trialId}`, (ask) =>
    ask<Explanation>(`/runs/${trialId}/analysis`).catch(() => null),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const explain = async () => {
    setBusy(true);
    setError(null);
    try {
      await request(`/runs/${trialId}/analysis`, { method: "POST" });
      saved.reload();
    } catch (err) {
      setError(messageOf(err));
    }
    setBusy(false);
  };

  const report = saved.data;
  return (
    <div className="mb-4">
      {error && <Note tone="bad">{error}</Note>}
      {report && (
        <div className="mb-2 rounded-md border border-line p-4">
          <p className="font-medium">Why it failed, according to {report.model_name}</p>
          <p>{report.content.summary}</p>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {report.content.causes.map((c, i) => (
              <li key={i}>
                {c.explanation}{" "}
                <span className="text-muted">
                  (step {c.event_numbers.join(", ")}
                  {c.documents.length > 0 && `; ${c.documents.join(", ")}`})
                </span>
              </li>
            ))}
          </ul>
          {report.content.suggestions.length > 0 && (
            <>
              <p className="mt-2 font-medium">To try</p>
              <ul className="list-disc pl-5">
                {report.content.suggestions.map((s, i) => (
                  <li key={i}>{s}</li>
                ))}
              </ul>
            </>
          )}
          <p className="mt-2 text-muted">
            An opinion to check, not a finding.
            {report.content.unsupported_claims_dropped > 0 &&
              ` ${report.content.unsupported_claims_dropped} claims with no recorded step were left out.`}
          </p>
        </div>
      )}
      {canEdit && model.data?.configured && (
        <Button disabled={busy} onClick={() => void explain()}>
          {busy ? "Explaining…" : report ? "Explain again" : "Explain this failure"}
        </Button>
      )}
    </div>
  );
}
