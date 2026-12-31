# One image for every Python process (API, producer, consumer, detector,
# maintenance, migrations). Compose picks the process with `command:`.
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# Dependencies first, so a code change does not reinstall them.
COPY requirements.lock .
RUN pip install --require-hashes -r requirements.lock

COPY src ./src
COPY scripts ./scripts
COPY sql ./sql

# Do not run as root inside the container.
RUN useradd --system --no-create-home app
RUN mkdir /reference && chown app /reference
USER app

CMD ["uvicorn", "interdomain.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
