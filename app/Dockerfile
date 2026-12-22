FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt && useradd --create-home --uid 10001 vacuum && mkdir /data && chown vacuum:vacuum /data
COPY vacuum ./vacuum
USER vacuum
ENV VACUUM_DB=/data/vacuum.sqlite3
EXPOSE 8000
# Liveness only: /api/health never contacts the robot or the cloud.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python","-c","import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=4).status==200 else 1)"]
CMD ["uvicorn","vacuum.main:app","--host","0.0.0.0","--port","8000"]
