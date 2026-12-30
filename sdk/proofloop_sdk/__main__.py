"""Run your agent's waiting trials from the command line.

    PROOFLOOP_API_KEY=... python -m proofloop_sdk package.module:function \
        --url https://proofloop.example.com --version <agent version id>

The function is imported from the current directory and runs on your machine.
"""

import argparse
import importlib
import os
import sys

from proofloop_sdk import Agent, ProofLoop


def load(entrypoint: str) -> Agent:
    module, _, name = entrypoint.partition(":")
    if not module or not name:
        raise SystemExit("Give the agent as package.module:function")
    agent = getattr(importlib.import_module(module), name, None)
    if not callable(agent):
        raise SystemExit(f"{module} has no function called {name}")
    return agent


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="proofloop_sdk", description="Run waiting trials.")
    parser.add_argument("agent", help="your agent, as package.module:function")
    parser.add_argument("--url", required=True, help="the ProofLoop server")
    parser.add_argument("--version", required=True, help="the agent version id")
    parser.add_argument("--once", action="store_true", help="stop when nothing is waiting")
    args = parser.parse_args(argv)
    key = os.environ.get("PROOFLOOP_API_KEY")
    if not key:
        raise SystemExit("Set PROOFLOOP_API_KEY to an API key of your project.")
    sys.path.insert(0, os.getcwd())
    agent = load(args.agent)
    client = ProofLoop(args.url, key)
    if args.once:
        print(f"Ran {client.run_pending(args.version, agent)} trials.")
        return
    print("Waiting for trials. Press Ctrl+C to stop.")
    try:
        client.serve(args.version, agent)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
