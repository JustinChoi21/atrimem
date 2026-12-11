# Atrium as one OCI image (ADR-005 ①): the core wheel and its locked runtime dependencies on
# python:3.11-slim, run as a non-root user, data in the one volume /data, plain HTTP on 8080 for the
# front door. Build it with ops/deploy/build-image.sh (RUNBOOK §6.20), which sends `git archive` of
# the tracked build inputs as the context — a plain `docker build .` of a working tree would carry
# untracked files under atrium/ into the wheel.
#
# Needs Docker Engine 25 or later (HEALTHCHECK --start-interval). No BuildKit-only syntax, so the
# classic builder builds it too — for the Docker host's own architecture only.
#
# Base images are pinned to the digest of their multi-arch index (issue 200): the tag says what it is,
# the digest decides what is pulled. To update one, read the tag's current index digest
# (`docker buildx imagetools inspect <image:tag>`) and replace the part after `@`.
ARG PYTHON_IMAGE=python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.4@sha256:9f130421e930bfbdc563c00740466603f8723158e90297d07957c2294640262b

FROM ${UV_IMAGE} AS uv

# -- stage 1: the wheel (RUNBOOK §6.18) and a virtual environment from the lock ---------------------
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1
WORKDIR /src
COPY pyproject.toml uv.lock .gitignore ./
COPY atrium ./atrium
# The runtime dependencies come from uv.lock with their hashes; the wheel goes in without resolving.
# The one wheel in /dist is named after the distribution (`atrimem` or `atrium`).
# No pip in the venv, and bytecode compiled now: /opt is root-owned and read-only at run time.
RUN uv build --wheel --out-dir /dist \
 && uv export --frozen --no-dev --no-emit-project --format requirements-txt -o /dist/requirements.txt \
 && python -m venv --without-pip /opt/atrium \
 && uv pip install --python /opt/atrium/bin/python --compile-bytecode --require-hashes --no-deps \
      -r /dist/requirements.txt \
 && uv pip install --python /opt/atrium/bin/python --compile-bytecode --no-deps /dist/*.whl

# -- stage 2: the runtime --------------------------------------------------------------------------
FROM ${PYTHON_IMAGE}
# age seals the backup archives (ADR-020 · atrium/core/store/seal.py). The user `atrium` (uid and gid
# 10001) owns /data and nothing else.
RUN apt-get update \
 && apt-get install -y --no-install-recommends age \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 atrium \
 && useradd --uid 10001 --gid atrium --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin atrium \
 && mkdir /data \
 && chown atrium:atrium /data \
 && chmod 700 /data
COPY --from=build /opt/atrium /opt/atrium
# The commit the image was built from, for the console's build line (atrium/app/checkout.py reads it
# only when the code does not run from a git checkout). Empty = the build line shows the version.
ARG ATRIUM_COMMIT=""
RUN if [ -n "$ATRIUM_COMMIT" ]; then \
      printf '%s\n' "$ATRIUM_COMMIT" > /opt/atrium/lib/python3.11/site-packages/atrium/BUILD_COMMIT; \
    fi
ENV PATH=/opt/atrium/bin:$PATH \
    ATRIUM_DATA=/data \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER atrium
WORKDIR /data
VOLUME /data
EXPOSE 8080
# /healthz with the interpreter the image already has — no curl or wget.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=2s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"]
ENTRYPOINT ["atrium"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8080"]
