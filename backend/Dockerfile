# Poste de commandement : serveur NestJS + dashboard Next.js (export statique servi par NestJS)
FROM node:22-alpine AS build
WORKDIR /app
COPY backend/package*.json backend/
RUN cd backend && npm ci --no-audit --no-fund
COPY dashboard/package*.json dashboard/
RUN cd dashboard && npm ci --no-audit --no-fund
COPY backend backend
COPY dashboard dashboard
RUN cd backend && npm run build && cd ../dashboard && NEXT_TELEMETRY_DISABLED=1 npm run build

FROM node:22-alpine
WORKDIR /app
COPY backend/package*.json backend/
RUN cd backend && npm ci --omit=dev --no-audit --no-fund
COPY --from=build /app/backend/dist backend/dist
COPY --from=build /app/dashboard/out dashboard/out
EXPOSE 3001
WORKDIR /app/backend
CMD ["node", "dist/main.js"]
