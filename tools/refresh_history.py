"""Warm the per-tournament equity caches after a local shared import."""
from pathlib import Path

from poker_hand_review.web_server import (
    WebServerConfig,
    analyze_data_payload,
    list_data_files_payload,
)


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    config = WebServerConfig(root, None, None, 120)
    files = list_data_files_payload(config)["files"]
    for kind in ("bounty", "regular"):
        count = 0
        for file in files:
            if file["format"] != kind:
                continue
            result = analyze_data_payload({"files": [file["name"]]}, config)
            hands = len(result["reports"][0]["hands"])
            if hands != file["hand_count"]:
                raise ValueError("review hand count mismatch")
            count += hands
        print(f"review {kind}: {count}", flush=True)


if __name__ == "__main__":
    main()
