FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl ffmpeg tzdata util-linux && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY hostless/adventures_bot.py hostless/check.py hostless/service.py ./
COPY adventures_bot.sqlite3 ./history_seed.sqlite3
EXPOSE 8080
CMD ["python", "service.py"]
