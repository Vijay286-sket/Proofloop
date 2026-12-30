"use client";

import { useParams } from "next/navigation";
import { AgentForm } from "@/components/AgentForm";
import { Empty, Loading, PageHeader } from "@/components/ui";
import { useAgents } from "@/lib/data";

export default function NewVersionPage() {
  const { id } = useParams<{ id: string }>();
  const agents = useAgents();
  if (!agents.data) return <Loading of={[agents]} />;
  const agent = agents.data.find((a) => a.id === id);
  if (!agent) return <Empty title="This agent is not in this project" />;
  return (
    <>
      <PageHeader
        title={`New version of ${agent.name}`}
        parent={{ href: `/agents/${id}`, text: agent.name }}
        about="Register a version after you change the prompt, model or code. Then run the same tests on it."
      />
      <AgentForm agent={agent} base={agent.versions[0]} />
    </>
  );
}
