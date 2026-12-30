import { AgentForm } from "@/components/AgentForm";
import { Sample } from "@/components/Sample";
import { PageHeader } from "@/components/ui";

const SAMPLE = `def run(input_payload, tools, config):
    # input_payload  the task from the test
    # tools          the environment's tools, by name
    volumes = tools["list_volumes"]()
    ...
    return {"message": "Freed 40 GB."}`;

export default function NewAgentPage() {
  return (
    <>
      <PageHeader
        title="Connect agent"
        parent={{ href: "/agents", text: "Agents" }}
        about="Tell ProofLoop which code runs your agent. The agent must use the tools it is given, so that ProofLoop can see what it does."
      />
      <AgentForm />
      <Sample title="What the function looks like" code={SAMPLE} />
    </>
  );
}
