"""Connect an agent on your machine to ProofLoop.

Your agent has the same shape as any ProofLoop Python agent:

    def agent(task, tools, config):
        tools["inspect"](item="b1")      # acts in ProofLoop's practice world
        return {"report": {...}}

Then:

    ProofLoop("https://proofloop.example.com", api_key).serve(version_id, agent)

Your agent must use only the tools it is given. Any other tool it holds acts for real.
"""

import time
import traceback
from collections.abc import Callable
from typing import Any

import httpx

__all__ = ["ProofLoop", "ProofLoopError", "ToolError", "verify_signature"]

Agent = Callable[[dict[str, Any], dict[str, Callable[..., Any]], dict[str, Any]], dict[str, Any]]


class ProofLoopError(RuntimeError):
    """ProofLoop refused a request."""


class ToolError(ValueError):
    """A tool call was refused or failed, just as it would be for an agent inside ProofLoop."""


def verify_signature(key: str, timestamp: str, body: bytes, signature: str) -> bool:
    """For agents called over HTTP: check that a request really came from ProofLoop."""
    import hashlib
    import hmac

    expected = hmac.new(key.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    fresh = timestamp.isdigit() and abs(time.time() - int(timestamp)) < 300
    return fresh and hmac.compare_digest(f"sha256={expected.hexdigest()}", signature)


class ProofLoop:
    """A connection to one ProofLoop project."""

    def __init__(self, url: str, api_key: str, *, http: httpx.Client | None = None) -> None:
        self._base = f"{url.rstrip('/')}/api/v1/agent-link"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._http = http or httpx.Client(timeout=60)

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        response = self._http.post(f"{self._base}{path}", json=body, headers=self._headers)
        if response.status_code >= 300:
            try:
                reason = response.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                reason = f"HTTP {response.status_code}"
            raise ProofLoopError(reason)
        return response.json()

    def claim(self, agent_version_id: str) -> dict[str, Any] | None:
        """Take the next waiting trial, or None."""
        return self._post("/claim", {"agent_version_id": str(agent_version_id)})["run"]

    def call_tool(self, run_id: str, tool: str, arguments: dict[str, Any]) -> Any:
        answer = self._post(f"/runs/{run_id}/tools/{tool}", {"arguments": arguments})
        if not answer["ok"]:
            raise ToolError(answer["error"])
        return answer["result"]

    def _tools(self, run: dict[str, Any]) -> dict[str, Callable[..., Any]]:
        def bind(name: str) -> Callable[..., Any]:
            def tool(**arguments: Any) -> Any:
                return self.call_tool(run["run_id"], name, arguments)

            tool.__name__ = name
            definition = next(t for t in run["tools"] if t["name"] == name)
            tool.__doc__ = definition["description"]
            tool.input_schema = definition.get("input_schema", {})  # type: ignore[attr-defined]
            return tool

        return {definition["name"]: bind(definition["name"]) for definition in run["tools"]}

    def run_one(self, agent_version_id: str, agent: Agent) -> bool:
        """Carry out one waiting trial. Returns False if there was none."""
        run = self.claim(agent_version_id)
        if run is None:
            return False
        task = {**run["input"]}
        try:
            output = agent(task, self._tools(run), run["config"])
            if not isinstance(output, dict):
                raise TypeError("The agent must return a dictionary.")
            body: dict[str, Any] = {"output": output}
        except Exception as exc:  # noqa: BLE001 - a crashing agent is a result worth recording
            traceback.print_exc()
            body = {"error": f"{type(exc).__name__}: {exc}"[:2000]}
        try:
            self._post(f"/runs/{run['run_id']}/complete", body)
        except ProofLoopError as exc:  # such as a trial that ran out of time
            print(f"ProofLoop did not accept the result: {exc}")
        return True

    def run_pending(self, agent_version_id: str, agent: Agent) -> int:
        """Carry out every waiting trial and return how many there were."""
        done = 0
        while self.run_one(agent_version_id, agent):
            done += 1
        return done

    def serve(self, agent_version_id: str, agent: Agent, *, poll_seconds: float = 3.0) -> None:
        """Keep carrying out trials until stopped."""
        while True:
            if not self.run_pending(agent_version_id, agent):
                time.sleep(poll_seconds)
