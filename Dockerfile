FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

RUN useradd --create-home --uid 10001 fangergate \
    && install -d -o fangergate -g fangergate /data /app

COPY requirements-dev.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements-dev.txt

COPY --chown=fangergate:fangergate pyproject.toml ./
COPY --chown=fangergate:fangergate fangergate ./fangergate
COPY --chown=fangergate:fangergate tests ./tests

USER fangergate
CMD ["python", "-c", "print('FangerGate: container ready, no service yet')"]
