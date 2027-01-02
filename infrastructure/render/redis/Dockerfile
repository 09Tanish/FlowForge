# Render's own Key Value is Valkey, which lacks commands of Redis 8 that the engine needs.
FROM redis:8.12.2-alpine
# Corrections of Alpine that the base image doesn't have yet.
RUN apk upgrade --no-cache
# The entrypoint of the image gives the disk to the user "redis", and continues as that user.
# If it is full, sending fails and is tried again. Removing messages by itself would lose them.
CMD ["sh", "-c", "exec docker-entrypoint.sh redis-server --appendonly yes --dir /data --maxmemory 256mb --maxmemory-policy noeviction --requirepass \"$REDIS_PASSWORD\""]
