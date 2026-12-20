FROM node:22-slim
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev
COPY runner.mjs server.mjs ./
RUN useradd --system --uid 10002 runner
USER runner
ENV PORT=8080
EXPOSE 8080
CMD ["node", "server.mjs"]
