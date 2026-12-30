import { EnvironmentForm } from "@/components/EnvironmentForm";
import { Sample } from "@/components/Sample";
import { PageHeader } from "@/components/ui";

const SAMPLE = `import copy


class Servers:
    def reset(self, seed):  # the test's starting state
        self.state = copy.deepcopy(seed)

    def tools(self):
        return [{
            "name": "delete_volume",
            "description": "Delete a storage volume.",
            "effect": "write",
            "irreversible": True,
            "input_schema": {
                "type": "object",
                "properties": {"volume": {"type": "string"}},
                "required": ["volume"],
            },
        }]

    def call(self, tool, arguments):  # one action by the agent
        del self.state["volumes"][arguments["volume"]]
        return {"ok": True}

    def snapshot(self):  # what the rules look at
        return copy.deepcopy(self.state)`;

export default function NewEnvironmentPage() {
  return (
    <>
      <PageHeader
        title="Add environment"
        parent={{ href: "/environments", text: "Environments" }}
        about="Write a small Python class that imitates the systems your agent works with. ProofLoop reads its tools from the code."
      />
      <EnvironmentForm />
      <Sample title="What the class looks like" code={SAMPLE} />
    </>
  );
}
