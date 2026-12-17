# Linux amd64. Keep model downloads out of Git and out of the account volume.
FROM python:3.12-slim-trixie AS model
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && mkdir -p /opt/llama /opt/models
RUN curl -fsSL --retry 4 --proto '=https' --proto-redir '=https' \
    https://github.com/ggml-org/llama.cpp/releases/download/b13385/llama-b13385-bin-ubuntu-x64.tar.gz -o /tmp/llama.tar.gz \
    && echo 'a2c21b2991bfeb288d178a7d8ec14ccdf015a8efed5705d1284b659fa1b4f687  /tmp/llama.tar.gz' | sha256sum -c - \
    && tar -xzf /tmp/llama.tar.gz --strip-components=1 -C /opt/llama
RUN curl -fsSL --retry 4 --proto '=https' --proto-redir '=https' \
    https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf \
    -o /opt/models/qwen.gguf \
    && echo '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e  /opt/models/qwen.gguf' | sha256sum -c -

FROM python:3.12-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 LD_LIBRARY_PATH=/opt/llama
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libgomp1 libstdc++6 libssl3t64 \
    && pip install --no-cache-dir uv==0.10.6
COPY pyproject.toml uv.lock README.md CHARTER.md LICENSE ./
RUN uv sync --no-dev --locked --no-install-project --no-cache
COPY src ./src
COPY configs ./configs
COPY benchmarks ./benchmarks
COPY docs ./docs
RUN uv sync --no-dev --locked --no-cache && .venv/bin/python -c 'from siri.hosted.preview import main'
COPY --from=model /opt/llama /opt/llama
RUN /opt/llama/llama-server --version
COPY --from=model /opt/models /opt/models
EXPOSE 8080
CMD ["/app/.venv/bin/python", "-m", "siri.hosted.preview"]
