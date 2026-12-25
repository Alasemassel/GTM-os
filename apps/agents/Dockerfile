# GTM OS agents engine (Hyko's research agents): FastAPI on the internal network only, no web app of its own.
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ISSUE_RADAR_DB=sqlite:////data/issue-radar.db \
    ISSUE_RADAR_BACKUP_DIR=/backups
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir --timeout 120 --retries 5 -r requirements.txt
COPY issue_radar ./issue_radar
# The agents keep their notes and state under ./data: point that at the data volume. uid 10001 owns existing volumes.
RUN useradd --system --uid 10001 radar \
    && mkdir -p /data /backups \
    && ln -s /data /app/data \
    && chown -R radar /data /backups
USER radar
VOLUME ["/data", "/backups"]
EXPOSE 8000
CMD ["uvicorn", "issue_radar.main:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8000"]
