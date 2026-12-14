FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app/Backend
COPY Backend/requirements.txt ./requirements.txt
RUN python -m pip install --upgrade pip && python -m pip install -r requirements.txt \
    && addgroup --system --gid 10001 bloodbridge \
    && adduser --system --uid 10001 --ingroup bloodbridge --home /app bloodbridge
COPY --chown=bloodbridge:bloodbridge Backend/ ./
COPY --chown=bloodbridge:bloodbridge Frontend/ /app/Frontend/
USER bloodbridge

EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--access-logfile", "-", "--error-logfile", "-", "app:app"]
