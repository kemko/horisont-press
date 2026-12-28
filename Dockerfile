FROM python:3.15-slim-trixie

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libharfbuzz-subset0 libjpeg-turbo-progs libpango-1.0-0 libpangoft2-1.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --home-dir /data horisont-press

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY horisont_press/ horisont_press/
RUN python -m pip install --no-cache-dir .

USER horisont-press
WORKDIR /data
ENTRYPOINT ["horisont-press"]
CMD ["--help"]
