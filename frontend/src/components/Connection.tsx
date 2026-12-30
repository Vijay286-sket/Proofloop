"use client";

import React, { useState } from "react";
import { Button, ButtonLink, Code, Note, Section } from "@/components/ui";
import { AgentVersion } from "@/lib/api";
import { messageOf } from "@/lib/data";
import { useSession } from "@/lib/session";

export const CONNECTIONS: Record<string, string> = {
  custom_python: "Plain Python on the ProofLoop server",
  langgraph: "LangGraph on the ProofLoop server",
  http: "Web address that ProofLoop calls",
  sdk: "SDK: your machine connects to ProofLoop",
  trace: "Recordings that you upload",
};

const Pre = ({ children }: { children: string }) => (
  <pre tabIndex={0} className="overflow-x-auto rounded-md border border-line bg-subtle p-3 font-mono text-[13px]">
    {children}
  </pre>
);

/** What to do next, for agents that run outside ProofLoop. */
export function Connection({ agentId, version }: { agentId: string; version: AgentVersion }) {
  const { request, canEdit } = useSession();
  const [key, setKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const server = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

  if (version.adapter_type === "sdk") {
    return (
      <Section
        title="Connect your agent"
        about="Start a run here, then run this on the machine that has your agent. It needs an API key from Settings."
      >
        <Pre>{`# PROOFLOOP_API_KEY holds the key
python -m proofloop_sdk my_agents.on_call:run \\
  --url ${server} \\
  --version ${version.id}`}</Pre>
      </Section>
    );
  }
  if (version.adapter_type === "trace") {
    return (
      <Section
        title="Recordings"
        about="ProofLoop judges what a recording shows. It cannot see what the recording leaves out."
      >
        {canEdit && <ButtonLink href={`/agents/${agentId}/upload`}>Upload a recording</ButtonLink>}
      </Section>
    );
  }
  if (version.adapter_type !== "http" || !canEdit) return null;

  const show = async () => {
    setError(null);
    try {
      const answer = await request<{ key: string }>(
        `/agents/${agentId}/versions/${version.id}/signing-key`,
      );
      setKey(answer.key);
    } catch (err) {
      setError(messageOf(err));
    }
  };
  return (
    <Section
      title="Signing key"
      about="Your agent can use it to check that a request really came from ProofLoop."
      action={!key && <Button onClick={() => void show()}>Show key</Button>}
    >
      {error && <Note tone="bad">{error}</Note>}
      {key && <Code>{key}</Code>}
    </Section>
  );
}
