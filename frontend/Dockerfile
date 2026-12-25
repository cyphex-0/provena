# syntax=docker/dockerfile:1

FROM node:26.15-slim AS deps
WORKDIR /app
COPY package.json package-lock.json ./
COPY scripts/sync-pdf-worker.mjs ./scripts/sync-pdf-worker.mjs
RUN npm ci


FROM node:26.15-slim AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# Next.js inlines NEXT_PUBLIC_* into client bundles at build time
ARG NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
ARG NEXT_PUBLIC_AUTH_TRANSPORT=cookie
ARG NEXT_PUBLIC_UPLOAD_STRATEGY=direct_backend
ARG NEXT_PUBLIC_S3_ORIGIN=
ARG NEXT_PUBLIC_TURNSTILE_MODE=off
ARG NEXT_PUBLIC_TURNSTILE_SITE_KEY=

ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL \
    NEXT_PUBLIC_AUTH_TRANSPORT=$NEXT_PUBLIC_AUTH_TRANSPORT \
    NEXT_PUBLIC_UPLOAD_STRATEGY=$NEXT_PUBLIC_UPLOAD_STRATEGY \
    NEXT_PUBLIC_S3_ORIGIN=$NEXT_PUBLIC_S3_ORIGIN \
    NEXT_PUBLIC_TURNSTILE_MODE=$NEXT_PUBLIC_TURNSTILE_MODE \
    NEXT_PUBLIC_TURNSTILE_SITE_KEY=$NEXT_PUBLIC_TURNSTILE_SITE_KEY \
    NEXT_TELEMETRY_DISABLED=1

RUN npm run build


FROM node:26.15-slim AS runner
WORKDIR /app

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

RUN groupadd --system --gid 10001 nodejs \
    && useradd --system --uid 10001 --gid nodejs --no-create-home --home-dir /app --shell /usr/sbin/nologin nextjs

# Static assets + public/ (required so pdf.worker.min.mjs is served)
COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

RUN mkdir -p .next/cache && chown -R nextjs:nodejs .next/cache

USER nextjs

EXPOSE 3000

CMD ["node", "server.js"]
