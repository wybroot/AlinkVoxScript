ARG RUNTIME=dependencies
FROM python@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 AS dependencies
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-noto-cjk libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 && rm -rf /var/lib/apt/lists/*
COPY requirements.lock requirements-diarization.txt ./
RUN pip install --no-cache-dir -r requirements.lock
ARG WITH_PYANNOTE=0
RUN if [ "$WITH_PYANNOTE" = 1 ]; then python -m venv /opt/pyannote && \
    /opt/pyannote/bin/pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.5.1 torchaudio==2.5.1 && \
    /opt/pyannote/bin/pip install --no-cache-dir -r requirements-diarization.txt; fi

FROM ${RUNTIME}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=UTC HOME=/tmp
WORKDIR /app
COPY app app
COPY asr_service asr_service
COPY alembic alembic
COPY alembic.ini .
RUN mkdir -p /data && chown 10001:10001 /data
USER 10001:10001
CMD ["uvicorn","app.main:create_app","--factory","--host","0.0.0.0","--port","8000","--workers","1","--ws","websockets-sansio","--ws-max-size","65536","--ws-max-queue","16","--no-access-log","--proxy-headers","--forwarded-allow-ips=*"]
