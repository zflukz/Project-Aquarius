# Interface web app (React + Leaflet, Esri World Imagery tiles like Grafana). Build context: repo root.
FROM node:20-alpine AS build
WORKDIR /app
COPY Interface/package.json Interface/package-lock.json ./
RUN npm ci
COPY Interface/ ./
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /app/dist /usr/share/nginx/html
# control_api.py inside drone-control (compose sets it too)
ENV CONTROL_API_URL=http://drone-control:8086
COPY docker/interface/default.conf.template /etc/nginx/templates/default.conf.template
