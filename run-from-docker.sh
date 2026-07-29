#!/usr/bin/env bash

docker compose up --build -d viewer
COLUMNS=$(tput cols) LINES=$(tput lines) \
  docker compose -f docker-compose.yml -f docker-compose.console.yml run --rm collector