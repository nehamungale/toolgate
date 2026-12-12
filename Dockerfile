# Toolgate as an MCP proxy. Point your MCP client at:
#   docker run -i --rm -v toolgate-state:/app/state toolgate
# The volume keeps pins (your reviews), the review queue and the audit log between runs.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project --extra postgres
COPY src ./src
COPY data/labels ./data/labels
COPY examples ./examples
RUN uv sync --frozen --no-dev --extra postgres
RUN useradd --create-home toolgate && mkdir -p /app/state && chown toolgate /app/state
USER toolgate
VOLUME /app/state
# First run: seed the pins with the reviewed demo definitions; later runs keep yours.
ENTRYPOINT ["sh", "-c", "[ -f /app/state/pins.json ] || { cp /app/data/labels/demo-definitions.json /app/state/pins.json; cp /app/data/labels/demo-definitions.snapshots.json /app/state/pins.snapshots.json; }; exec python -m toolgate.proxy \"$@\"", "--"]
CMD ["examples/proxy-config.docker.json"]
