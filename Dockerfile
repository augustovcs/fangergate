# The panel's TypeScript. Node stays in this stage.
FROM node:24.14.0-slim AS panel
RUN npm install -g typescript@5.9.3
COPY web /src/web
RUN tsc -p /src/web

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# gitleaks, pinned, with the checksum of its release.
RUN set -eu; \
    case "$(dpkg --print-architecture)" in \
      amd64) arch=x64; sum=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb ;; \
      arm64) arch=arm64; sum=e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080 ;; \
      *) exit 1 ;; \
    esac; \
    python -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], '/tmp/gitleaks.tgz')" \
      "https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_$arch.tar.gz"; \
    echo "$sum  /tmp/gitleaks.tgz" | sha256sum -c -; \
    tar -xzf /tmp/gitleaks.tgz -C /usr/local/bin gitleaks; \
    rm /tmp/gitleaks.tgz

# Semgrep has its own environment so its dependencies never meet the API's.
RUN python -m venv /opt/semgrep \
    && /opt/semgrep/bin/pip install --no-cache-dir --disable-pip-version-check semgrep==1.190.0 \
    && ln -s /opt/semgrep/bin/semgrep /usr/local/bin/semgrep

RUN useradd --create-home --uid 10001 fangergate \
    && install -d -o fangergate -g fangergate /data /app

COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements-dev.txt

COPY --chown=fangergate:fangergate pyproject.toml ./
COPY --chown=fangergate:fangergate fangergate ./fangergate
COPY --chown=fangergate:fangergate tests ./tests
COPY --chown=fangergate:fangergate evals ./evals
COPY --from=panel /src/fangergate/api/static/app.js ./fangergate/api/static/

USER fangergate
EXPOSE 8000
CMD ["uvicorn", "--factory", "fangergate.api.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
