#!/bin/bash
# Build and run ParcelTrack on a single Docker host (e.g. an EC2 instance).
#
#   sudo bash deploy/deploy.sh setup    first time: start PostgreSQL, build, load all data
#   sudo bash deploy/deploy.sh update   later: pull new code, rebuild, restart the app (data kept)
#
# Two containers on a private Docker network:
#   db   PostgreSQL 16; NOT published to the internet, only the app can reach it
#   app  FastAPI on port 8000, published as port 80
set -euo pipefail
cd "$(dirname "$0")/.."

MODE=${1:-update}
ENV_FILE=/etc/parceltrack.env
APP_TZ="IST-5:30"   # India time as a POSIX TZ string (works without tz data in the image)

# Database password: generated once on the server, readable by root only, never in git.
if [ ! -f "$ENV_FILE" ]; then
  PW=$(openssl rand -hex 24)
  umask 077
  cat > "$ENV_FILE" <<EOF
POSTGRES_USER=parceltrack
POSTGRES_DB=parceltrack
POSTGRES_PASSWORD=$PW
DATABASE_URL=postgresql://parceltrack:$PW@db:5432/parceltrack
EOF
fi

docker network inspect pt >/dev/null 2>&1 || docker network create pt

if ! docker ps -a --format '{{.Names}}' | grep -qx db; then
  docker run -d --name db --network pt --restart unless-stopped \
    --env-file "$ENV_FILE" -v pgdata:/var/lib/postgresql/data \
    postgres:16-alpine -c timezone=Asia/Kolkata
fi
# -h 127.0.0.1: the image's first-boot init server has no TCP, so this waits for the real one
until docker exec db pg_isready -h 127.0.0.1 -U parceltrack -d parceltrack >/dev/null 2>&1; do sleep 2; done

if [ "$MODE" = "update" ]; then
  git pull --ff-only
fi

docker build -t parceltrack .

if [ "$MODE" = "setup" ]; then
  docker run --rm --network pt --env-file "$ENV_FILE" -e TZ="$APP_TZ" parceltrack python -m etl.setup_db
fi

docker rm -f app >/dev/null 2>&1 || true
docker run -d --name app --network pt --restart unless-stopped -p 80:8000 \
  --env-file "$ENV_FILE" -e TZ="$APP_TZ" parceltrack

docker image prune -f >/dev/null
echo "ParcelTrack is running on port 80"
