FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/pjrpjr/patent-fda-breakout-oracle"
LABEL org.opencontainers.image.description="Zero-dependency USPTO/EPO claim design-around & FDA Orange Book 505(b)(2) cliff MCP server."
LABEL org.opencontainers.image.licenses="MIT"
LABEL io.modelcontextprotocol.server.name="io.github.pjrpjr/patent-fda-breakout-oracle"

RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python3 -m pip install --no-cache-dir --no-deps .

ENTRYPOINT ["patent-fda-mcp"]
