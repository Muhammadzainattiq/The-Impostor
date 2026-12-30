"""The Impostor finds the agent that a file has turned, and the line that did it.

  npx -y github:Muhammadzainattiq/hack3 mcp gate.json
      stand between an agent and its tools, and check its payments before they go out

  python -m impostor
      start the page and the server. This one needs the packages from requirements.txt
"""

import importlib.util
import os
import sys


def main() -> int:
    match sys.argv[1:]:
        case ["mcp", *words]:
            from .gate import main as mcp

            return mcp(words)
        case [] if importlib.util.find_spec("uvicorn"):
            return serve()
        case _:
            print(__doc__)
            return 2


def serve() -> int:
    import uvicorn

    uvicorn.run(
        "impostor.app:from_env",
        factory=True,
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", 8000)),
        proxy_headers=True,
        forwarded_allow_ips="*",
        timeout_graceful_shutdown=3,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
