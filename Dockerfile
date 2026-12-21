# Spotvervanger in Docker (sinds 9.4), voor AMD64 en ARM64. Uitleg: docs/docker.md.
#
# - Basis: de officiële Python-image op Debian 13 (trixie), vast op digest. Dezelfde Python als in de Windows-zip
#   (3.14.11); beveiligingsupdates van Debian komen via een nieuwe digest (Dependabot stelt die voor).
# - Pakketten: precies requirements.lock, gecontroleerd op hash en alleen als kant-en-klaar wheel.
# - Draait nooit als root (gebruiker 1000:1000, met user: in compose aan te passen) en bewaart alles in /data.
# - Proces 1 is de opstarter (spotapp/supervise.py): geeft stopsignalen door, start de app na code 75 opnieuw
#   (database importeren) en ruimt verweesde processen op, zoals tini.
# - Geen apt-get: alleen de vastgezette basis en de pakketten uit het lock-bestand, dus dezelfde commit geeft
#   hetzelfde image.
# Eén vaste regel voor de basis, zodat Dependabot hem kan bijwerken (nieuwe digest of nieuwe Python; die moet dan
# gelijk blijven aan EMBED_PYTHON in .github/workflows/windows-zip.yml, tests/test_docker.py bewaakt dat).
FROM python:3.14.11-slim-trixie@sha256:4f5e968fa5626f4e8cd05b669f930d985d25643c98017d71e4a013f42c5debe0 AS base

FROM base AS build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
COPY requirements.lock /tmp/requirements.lock
# Een eigen omgeving zonder pip erin; de pip van de basis installeert erin
RUN python -m venv --without-pip /opt/venv \
 && python -m pip --python /opt/venv/bin/python install --require-hashes --only-binary :all: --no-compile \
      -r /tmp/requirements.lock \
 && /opt/venv/bin/python -m compileall -q --invalidation-mode unchecked-hash /opt/venv/lib \
 && echo /app > "$(/opt/venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')/spotvervanger.pth"
# (spotvervanger.pth: de app is overal te laden, ook met een andere werkmap, docker exec of een apart proces)
COPY spotapp /app/spotapp
COPY VERSION LICENSE /app/
RUN python -m compileall -q --invalidation-mode unchecked-hash /app/spotapp

FROM base
ARG VERSION=dev
ARG REVISION=""
RUN printf '#!/bin/sh\nexec /opt/venv/bin/python -m spotapp "$@"\n' > /usr/local/bin/spotvervanger \
 && chmod 755 /usr/local/bin/spotvervanger \
 && mkdir -m 700 /data && chown 1000:1000 /data
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app /app
ENV SPOTAPP_RUNTIME=docker \
    SPOTAPP_DATA=/data \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH
WORKDIR /app
USER 1000:1000
VOLUME ["/data"]
EXPOSE 8765
# Ruime opstarttijd: na een update kan de database eenmalig worden omgebouwd
HEALTHCHECK --interval=30s --timeout=10s --start-period=5m --retries=3 CMD ["spotvervanger", "--healthcheck"]
ENTRYPOINT ["/opt/venv/bin/python", "-m", "spotapp.supervise"]
LABEL org.opencontainers.image.title="Spotvervanger" \
      org.opencontainers.image.description="Spotnet-client met webinterface: spots van Usenet, downloads via SABnzbd" \
      org.opencontainers.image.source="https://github.com/rvdbee/Spotvervanger" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      net.unraid.docker.icon="https://raw.githubusercontent.com/rvdbee/Spotvervanger/main/docs/assets/icon-256.png"
