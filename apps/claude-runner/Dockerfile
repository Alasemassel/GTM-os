FROM node:22-slim
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev
COPY runner.mjs server.mjs ./
# /claude holds the Claude login; a fresh named volume mounted there inherits this ownership.
RUN useradd --system --uid 10002 runner && mkdir -p /claude && chown runner:runner /claude
USER runner
ENV PORT=8080
EXPOSE 8080
CMD ["node", "server.mjs"]
