FROM python:3.13-alpine

# tzdata is required for localized window labels (TZ).
# Pillow is the only pip dependency: the musllinux wheel bundles FreeType/zlib/libpng,
# so no apk build deps are needed on amd64 or arm64. Pinned for deterministic PNG output.
RUN apk add --no-cache tzdata ca-certificates \
    && rm -rf /var/cache/apk/* \
    && pip install --no-cache-dir --root-user-action=ignore --only-binary=:all: pillow==12.3.0 \
    && addgroup -g 1000 app \
    && adduser -u 1000 -G app -D -H app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    MALLOC_ARENA_MAX=2 \
    DATA_DIR=/data \
    TZ=UTC

WORKDIR /app
COPY src /app/src

USER 1000:1000
CMD ["python3", "-m", "sub_helper"]
