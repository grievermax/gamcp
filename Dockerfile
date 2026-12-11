FROM ghcr.io/astral-sh/uv:0.13.13 AS uv
FROM ubuntu:26.04

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates python3 zlib1g \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy PYTHONDONTWRITEBYTECODE=1
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src/gamcp ./src/gamcp
RUN uv sync --locked --no-dev --no-editable --python /usr/bin/python3

USER 1000:1000
ENTRYPOINT ["/app/.venv/bin/gamcp"]
CMD ["--transport", "streamable-http"]
