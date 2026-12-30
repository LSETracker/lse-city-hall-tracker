# LSE City Hall Tracker - local screening console.
# The app is standard-library Python; no packages to install.
#
#   docker build -t lse-console .
#   docker run --rm -p 8000:8000 -v "$PWD/data:/app/data" lse-console
#
# Mount your data/ directory (with council.sqlite) at /app/data.
# The container binds 0.0.0.0 so it is reachable from the host.
# If you run Ollama on the host, point it at host.docker.internal:11434
# (already the default here) so model summaries work inside the container.

FROM python:3.12-slim

WORKDIR /app
COPY screen/ ./screen/
COPY site_builder/ ./site_builder/

ENV OLLAMA_HOST=http://host.docker.internal:11434
ENV OLLAMA_MODEL=qwen4:latest

EXPOSE 8000

CMD ["python3", "screen/app.py", "--db", "/app/data/council.sqlite", "--host", "0.0.0.0", "--port", "8000"]
