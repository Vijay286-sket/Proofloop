"use client";

import { useParams } from "next/navigation";
import { TestForm } from "@/components/TestForm";
import { Loading, PageHeader } from "@/components/ui";
import { Page, Test, TestVersion } from "@/lib/api";
import { useApi } from "@/lib/data";

export default function EditTestPage() {
  const { id } = useParams<{ id: string }>();
  const test = useApi<Test>(`/scenarios/${id}`);
  const versions = useApi<Page<TestVersion>>(`/scenarios/${id}/versions?limit=1`); // Newest first.
  if (!test.data || !versions.data) return <Loading of={[test, versions]} />;
  return (
    <>
      <PageHeader
        title={`New version of ${test.data.name}`}
        parent={{ href: `/tests/${id}`, text: test.data.name }}
        about="The old version stays as it is, so that its results remain true. Runs of the two versions cannot be compared directly."
      />
      <TestForm test={test.data} base={versions.data.items[0]} />
    </>
  );
}
