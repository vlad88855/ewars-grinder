FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 GRINDER_DATA=/data
WORKDIR /app
# часовий пояс для логів (TZ задається в docker-compose.yml)
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY grinder ./grinder
COPY config.example.yaml .env.example ./
# дані (config.yaml, .env, сесія, state.json, лог) — у томі /data, код окремо
VOLUME ["/data"]
STOPSIGNAL SIGTERM
CMD ["python", "-m", "grinder"]
