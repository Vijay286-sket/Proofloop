"use client";

import { useParams } from "next/navigation";
import { TrialView } from "@/components/TrialView";
import { Loading, PageHeader } from "@/components/ui";
import { useLoad } from "@/lib/data";

interface Evaluation {
  id: string;
  test_run_id: string;
  created_at: string;
}

export default function TrialPage() {
  const { id } = useParams<{ id: string }>();
  // The API cannot look an evaluation up by trial, so go through the list.
  const evaluation = useLoad(`evaluation of ${id}`, async (request) => {
    for (let offset = 0; ; offset += 200) {
      const page = await request<Evaluation[]>(`/evaluations?limit=200&offset=${offset}`);
      const mine = page
        .filter((e) => e.test_run_id === id)
        .sort((a, b) => b.created_at.localeCompare(a.created_at));
      if (mine.length > 0) return mine[0].id;
      if (page.length < 200) return null;
    }
  });
  return (
    <>
      <PageHeader title="Single trial" parent={{ href: "/runs", text: "Runs" }} />
      {evaluation.data === undefined ? (
        <Loading of={[evaluation]} />
      ) : (
        <TrialView trialId={id} evaluationId={evaluation.data} />
      )}
    </>
  );
}
