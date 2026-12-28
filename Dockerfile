FROM python:3.12-slim-trixie

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libharfbuzz-subset0 libjpeg-turbo-progs libpango-1.0-0 libpangoft2-1.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --home-dir /data horizonter

WORKDIR /app
COPY pyproject.toml README.md ./
COPY horizonter/ horizonter/
RUN python -m pip install --no-cache-dir .

USER horizonter
WORKDIR /data
ENTRYPOINT ["horizonter"]
CMD ["--help"]
