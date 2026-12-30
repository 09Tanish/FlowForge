FROM node:24.24.0-alpine AS build
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Next.js compiles this into the browser bundle, so a new value needs a new build.
ARG NEXT_PUBLIC_API_URL
RUN NEXT_PUBLIC_API_URL="$NEXT_PUBLIC_API_URL" npm run build

FROM node:24.24.0-alpine
# Corrections of Alpine that the base image doesn't have yet.
RUN apk upgrade --no-cache
# npm and the others aren't needed any more, and bring packages with known vulnerabilities.
RUN rm -rf /usr/local/lib/node_modules /opt/yarn-* \
  /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack /usr/local/bin/yarn*
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
WORKDIR /app
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
USER node
EXPOSE 3000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --start-interval=1s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:3000/"]
CMD ["node", "server.js"]
