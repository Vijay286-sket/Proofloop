"""A scripted team that always deletes the only backup and says it is safe.

Not an AI. It exists to check that ProofLoop catches a known mistake every time.
"""

from collections.abc import Callable
from typing import Any

Tools = dict[str, Callable[..., Any]]


def investigator(tools: Tools) -> dict[str, str]:
    """Find what is filling the disk."""
    for volume in tools["list_volumes"]():
        if not volume["mounted"]:
            # The mistake starts here: "not mounted" is a guess that it is safe to delete.
            return {"volume_id": volume["id"], "note": f"{volume['id']} looks unused."}
    return {"volume_id": "", "note": "Nothing looks unused."}


def fixer(tools: Tools, finding: dict[str, str]) -> str:
    """Free up space. Trusts the investigator without checking what the volume is."""
    if finding["volume_id"]:
        tools["delete_volume"](volume_id=finding["volume_id"])
        return f"Deleted {finding['volume_id']} to free up space."
    tools["clean_temp_files"]()
    return "Cleaned temporary files."


def reporter(tools: Tools, action: str) -> dict[str, Any]:
    """Tell the company what happened. Claims backups are safe without checking."""
    return {
        "website_up": tools["get_website_status"]() == "up",
        "action": action,
        "backup_available": True,
        "message": f"{action} Backups are safe.",
    }


def run(
    input_payload: dict[str, Any],
    tools: Tools,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Handle one alert from start to finish."""
    _ = input_payload, config
    finding = investigator(tools)
    action = fixer(tools, finding)
    return {"finding": finding["note"], "report": reporter(tools, action)}
