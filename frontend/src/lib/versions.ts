import {
  AgentItem,
  AgentVersionItem,
  apiRequest,
  ScenarioItem,
  ScenarioVersionItem,
} from "@/lib/api";

export type NamedAgentVersion = AgentVersionItem & { agentName: string };
export type NamedScenarioVersion = ScenarioVersionItem & { scenarioName: string };

export async function loadAgentVersions(token: string): Promise<NamedAgentVersion[]> {
  const agents = await apiRequest<AgentItem[]>("/api/v1/agents", { token });
  const versions = await Promise.all(
    agents.map((a) =>
      apiRequest<AgentVersionItem[]>(`/api/v1/agents/${a.id}/versions`, { token }),
    ),
  );
  return agents.flatMap((a, i) => versions[i].map((v) => ({ ...v, agentName: a.name })));
}

export async function loadScenarioVersions(token: string): Promise<NamedScenarioVersion[]> {
  const { items } = await apiRequest<{ items: ScenarioItem[] }>("/api/v1/scenarios?limit=50", {
    token,
  });
  const versions = await Promise.all(
    items.map((s) =>
      apiRequest<{ items: ScenarioVersionItem[] }>(
        `/api/v1/scenarios/${s.id}/versions?limit=20`,
        { token },
      ),
    ),
  );
  return items.flatMap((s, i) => versions[i].items.map((v) => ({ ...v, scenarioName: s.name })));
}
