import { Code, Note } from "@/components/ui";

export function WorkerNote() {
  return (
    <Note tone="warn">
      Runs wait until the worker is started. Start it in the backend folder:{" "}
      <Code>uv run python -m app.cli.worker</Code>
    </Note>
  );
}
