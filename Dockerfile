FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 fangergate \
    && install -d -o fangergate -g fangergate /data /app

COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements-dev.txt

COPY --chown=fangergate:fangergate pyproject.toml ./
COPY --chown=fangergate:fangergate fangergate ./fangergate
COPY --chown=fangergate:fangergate tests ./tests

USER fangergate
EXPOSE 8000
CMD ["uvicorn", "--factory", "fangergate.api.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
