# The only part that the internet reaches. Render ends HTTPS in front of it.
FROM caddy:2.11.9-alpine
# Corrections of Alpine that the base image doesn't have yet.
RUN apk upgrade --no-cache
# The file capability for ports below 1024. It isn't needed here, and an ordinary user may not get it.
RUN cp /usr/bin/caddy /usr/bin/plain && mv /usr/bin/plain /usr/bin/caddy
COPY Caddyfile /etc/caddy/Caddyfile
ENV XDG_CONFIG_HOME=/tmp XDG_DATA_HOME=/tmp
USER nobody
EXPOSE 10000
