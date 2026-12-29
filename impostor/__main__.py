"""Start the server: python -m impostor"""

import os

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
