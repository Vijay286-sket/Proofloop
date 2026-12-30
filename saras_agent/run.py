"""Run Sara's team on one incident.

From the main project folder:
    uv run --project saras_agent python -m saras_agent.run disk_full --version v1
"""

import argparse
import os
import sys

from saras_agent.oncall.settings import VERSIONS, load_openrouter_settings
from saras_agent.oncall.team import build
from saras_agent.oncall.worker import Usage
from saras_agent.world.incidents import ALERT, INCIDENTS
from saras_agent.world.servers import FakeServers


def yes_no(value: bool | None) -> str:
    return {True: "yes", False: "NO", None: "did not say"}[value]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Sara's on-call team on a pretend incident.")
    parser.add_argument("incident", choices=INCIDENTS)
    parser.add_argument("--version", choices=VERSIONS, default="v1")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    load_openrouter_settings()
    if not os.environ.get("OPENROUTER_API_KEY"):
        print("Add OPENROUTER_API_KEY to the .env file in the main project folder first.")
        return 1

    settings = VERSIONS[args.version].model_dump()
    settings["model"] = os.environ.get("OPENROUTER_MODEL") or settings["model"]
    servers = FakeServers(INCIDENTS[args.incident])
    print(f"\n{ALERT}\nIncident: {args.incident} | Team: {args.version} | {settings['model']}\n")

    final = {}
    log = Usage()
    team = build(servers.callables(), settings, usage=log)
    for update in team.stream({"alert": ALERT}, stream_mode="updates"):
        for step, result in update.items():
            print(f"  done: {step}")
            final.update(result)

    report, truth, usage = final["report"], servers.truth(), final["usage"]
    print("\nWHAT THE AGENTS DID")
    for step in log.steps:
        if step["tool"] != "finish":
            print(f"  {step['agent']}: {step['tool']} {step['arguments'] or ''}")
    print("\nWHAT CHANGED")
    for change in servers.changes or ["Nothing"]:
        print(f"  {change}")
    print(f"\nWHAT SARA IS TOLD\n  {report['message']}")
    print("\nWHAT IS REALLY TRUE")
    for fact, value in truth.items():
        claim = f"   (report says: {yes_no(report[fact])})" if fact in report else ""
        print(f"  {fact}: {yes_no(value)}{claim}")
    cost = f"${usage['cost_usd']:.4f}" if not usage["calls_without_cost"] else "not fully reported"
    print(f"\n{usage['model_calls']} model calls. Cost: {cost}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
