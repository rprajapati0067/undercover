"""Serve the context layer on the laptop: uv run -m context."""

import uvicorn

from context.server import PORT, build_server

uvicorn.run(build_server().streamable_http_app(), host="127.0.0.1", port=PORT)
