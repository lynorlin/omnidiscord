FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libopus0 \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
RUN pip install --no-cache-dir -e ".[ai-cloud]"

COPY src ./src
COPY docs ./docs
COPY .env.example ./.env.example

RUN mkdir -p /app/data /app/logs /app/transcripts

EXPOSE 8080

CMD ["python", "-m", "src.main", "--bot"]
