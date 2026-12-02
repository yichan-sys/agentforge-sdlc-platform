FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY web/ ./web/
COPY sample_repo/ ./sample_repo/
COPY docs/ ./docs/

RUN pip install --no-cache-dir -e ".[prod]"

EXPOSE 8080

CMD ["python", "-m", "agentforge.cli", "serve", "--host", "0.0.0.0", "--port", "8080"]
