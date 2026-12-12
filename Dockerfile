# Toolgate as an MCP proxy. Mount a config and point your MCP client at:
#   docker run -i --rm -v $PWD/examples:/app/examples toolgate examples/proxy-config.json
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
RUN useradd --create-home toolgate && mkdir -p /app/audit && chown toolgate /app/audit
USER toolgate
ENTRYPOINT ["python", "-m", "toolgate.proxy"]
CMD ["examples/proxy-config.json"]
