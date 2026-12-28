FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS dependencies
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund && chown node:node /app /app/node_modules
FROM dependencies AS development
COPY --chown=node:node . .
USER node
CMD ["npm", "run", "dev"]

FROM development AS checked
RUN npm test && npm run build

FROM nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8 AS production
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=checked /app/dist /usr/share/nginx/html
USER nginx
ENTRYPOINT ["nginx", "-g", "daemon off;"]
