ARG WEB_BUILD=dependencies
FROM node@sha256:fb4cd12c85ee03686f6af5362a0b0d56d50c58a04632e6c0fb8363f609372293 AS dependencies
WORKDIR /app
COPY package*.json ./
RUN npm ci
FROM ${WEB_BUILD} AS build
WORKDIR /app
COPY . .
RUN npm run build
FROM nginx@sha256:713fc2ebfd92e8217db451477182ee91944b123d2b1ee9fd5a8c6e91ca6c3a11
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
