"""Export a conversation (or any time range) to a self-contained HTML file.

    python -m src.export --name "Group Chat" --group --start "2026-06-13 20:15" \\
        --end "2026-06-13 23:40"
    python -m src.export --name "Group Chat" --group --start 2026-06-13   # whole day
"""

import json
import sys

import src

if __name__ == "__main__":
    result = json.loads(src.main("export_conversation", sys.argv[1:]))
    if "errorMessage" in result:
        sys.exit(result["errorMessage"])
    print(f"✅ Wrote {result['messages']} messages to {result['filePath']}")
