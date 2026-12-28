FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS dependencies
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund

FROM dependencies AS development
COPY tsconfig.json ./
COPY src ./src
COPY test ./test
USER node
CMD ["npm", "run", "dev"]

FROM development AS checked
USER root
RUN npm test && npm run build && npm prune --omit=dev --ignore-scripts --no-audit --no-fund

FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS production
WORKDIR /app
ENV NODE_ENV=production
COPY --from=checked /app/package.json ./
COPY --from=checked /app/dist ./dist
COPY --from=checked /app/node_modules ./node_modules
USER node
CMD ["node", "dist/index.js"]
