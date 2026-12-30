import { TestForm } from "@/components/TestForm";
import { PageHeader } from "@/components/ui";

export default function NewTestPage() {
  return (
    <>
      <PageHeader
        title="New test"
        parent={{ href: "/tests", text: "Tests" }}
        about="Put the agent in a situation, then say what must be true afterwards."
      />
      <TestForm />
    </>
  );
}
