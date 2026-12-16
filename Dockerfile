FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ default-jdk-headless \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY . /srv
RUN useradd -m appuser && mkdir -p /data && chown -R appuser /srv /data
USER appuser
EXPOSE 8000
CMD ["python", "-m", "app.main"]
