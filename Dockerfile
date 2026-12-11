FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md CHARTER.md ./
COPY src ./src
COPY configs ./configs
COPY benchmarks ./benchmarks
COPY docs ./docs

RUN uv sync --no-dev --extra postgres

CMD ["uv", "run", "siri", "relay", "start", "--host", "0.0.0.0"]
