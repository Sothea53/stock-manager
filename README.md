# Stock Manager

Small Flask admin: products, stock in/out, movement history, low stock alerts.

## Build and push

    docker login
    docker build --platform linux/amd64 -t mikey9898/stock-manager:1.0 .
    docker push mikey9898/stock-manager:1.0

## Deploy (ServerAvatar: Create application > Container > Paste compose)

1. `compose.sqlite.yml`: works alone, good for the first test.
2. `compose.mysql.yml`: uses the `stock-db` container on `stock-network`.

Container port: 8080. Health check: `/healthz`.
Replace every CHANGE_ME value; the app refuses to start otherwise.
Generate SECRET_KEY with `openssl rand -hex 32`.

## Run locally

    pip install -r requirements.txt
    SECRET_KEY=dev ADMIN_PASSWORD=dev COOKIE_SECURE=false SQLITE_PATH=/tmp/stock.db \
      gunicorn --preload --bind 127.0.0.1:8080 app:app

Data does not move from SQLite to MySQL automatically.
