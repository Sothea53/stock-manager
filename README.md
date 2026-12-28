# Stock Manager

A small stock admin built with Flask. One admin can manage products, record stock in and out, and see what is running low.

- [Features](#features)
- [How it is built](#how-it-is-built)
- [Run locally](#run-locally)
- [Configuration](#configuration)
- [First deployment](#first-deployment)
- [Deploy an update](#deploy-an-update)
- [Roll back](#roll-back)
- [Use MySQL instead of SQLite](#use-mysql-instead-of-sqlite)
- [Back up and restore](#back-up-and-restore)
- [Troubleshooting](#troubleshooting)
- [Security](#security)

## Features

- Products with SKU, name, price (USD), quantity and a low stock alert level
- Stock in and out, with an optional note and history (latest 100 movements shown)
- Stock cannot go below zero, even with simultaneous requests
- Search by name or SKU, and a low stock filter
- Totals for products, units, stock value and low stock items
- SQLite by default, MySQL when `DB_HOST` is set

## How it is built

| Path | Purpose |
|---|---|
| `app.py` | The whole application: settings, tables, routes |
| `templates/`, `static/` | HTML pages and CSS |
| `Dockerfile` | Image running Gunicorn on port 8080 as a non-root user |
| `.github/workflows/deploy.yml` | Builds and pushes the image on every push to `main` |
| `compose.sqlite.yml` | Deployment using a SQLite file in a volume |
| `compose.mysql.yml` | Deployment using a separate MySQL container |

```
git push → GitHub Actions builds the image → GHCR stores it → ServerAvatar pulls it
```

The last step is manual: click **Pull and redeploy** in ServerAvatar.

Tables are created on first start. There is no migration tool, so changing a column in `app.py` does not change an existing table.

## Run locally

Requires Python 3.13, the version used in the Docker image.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

SECRET_KEY=dev ADMIN_PASSWORD=dev COOKIE_SECURE=false SQLITE_PATH="$PWD/stock.db" \
  gunicorn --preload --bind 127.0.0.1:8080 app:app
```

Open <http://127.0.0.1:8080> and log in with `admin` / `dev`.

`COOKIE_SECURE=false` is only for local HTTP. Never set it in production.

## Configuration

All settings are environment variables.

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `SECRET_KEY` | Yes | | Signs login sessions. Changing it logs everyone out |
| `ADMIN_PASSWORD` | Yes | | Admin login password |
| `ADMIN_USERNAME` | No | `admin` | Admin login name, case-sensitive |
| `TIMEZONE` | No | `Asia/Phnom_Penh` | Time zone for dates in the history |
| `COOKIE_SECURE` | No | `true` | Send the login cookie over HTTPS only |
| `SQLITE_PATH` | No | `/data/stock.db` | SQLite file, used when `DB_HOST` is not set |
| `DB_HOST` | No | | MySQL host. Setting it switches the app to MySQL |
| `DB_PORT` | No | `3306` | MySQL port |
| `DB_DATABASE` | With `DB_HOST` | | MySQL database name |
| `DB_USERNAME` | With `DB_HOST` | | MySQL user |
| `DB_PASSWORD` | With `DB_HOST` | | MySQL password |

The app refuses to start if a required value is empty or still begins with `CHANGE_ME`.

Generate a `SECRET_KEY`:

```bash
openssl rand -hex 32
```

In a compose file, write a `$` inside a value as `$$`.

## First deployment

### 1. Build the image

Push to `main` and wait for the green check in the **Actions** tab. Each build is pushed with two tags:

- `ghcr.io/sothea53/stock-manager:latest`
- `ghcr.io/sothea53/stock-manager:<commit SHA>`

Image names must be all lowercase.

### 2. Give the server access to the private image

1. On GitHub, create a **classic** personal access token with only `read:packages`.
2. In ServerAvatar, open **Integrations → Docker Registries** and add registry `ghcr.io`, your GitHub username, and the token.

Note the token's expiry date. Pulls fail once it expires.

### 3. Create the application

1. Open **Applications → Create application → Container → Paste compose**.
2. Paste `compose.sqlite.yml`.
3. Check that the image is `ghcr.io/sothea53/stock-manager:latest`.
4. Replace the `CHANGE_ME` values **in ServerAvatar only**. Never commit real values.
5. If port 8080 is already used on the server, change only the left number, for example `127.0.0.1:8081:8080`.
6. Create the application, using container port `8080`.
7. On the app's **Container** page, select the GHCR registry and save.

### 4. Check it

```bash
docker ps
curl http://127.0.0.1:8080/healthz
```

Use the port shown before `->` in `docker ps`. Expected answer:

```json
{"database":"sqlite","status":"ok"}
```

Then log in at the `https://` address. Login does not work over plain `http://`.

## Deploy an update

```bash
git add .
git commit -m "Describe the change"
git push
```

1. Wait for the green check in **Actions**.
2. In ServerAvatar, open the app and click **Container → Pull and redeploy**.

## Roll back

1. Copy the full SHA of the last working commit.
2. In the app's **Compose File**, replace `latest` with it:

   ```yaml
   image: ghcr.io/sothea53/stock-manager:FULL_COMMIT_SHA
   ```

3. Redeploy. Change it back to `latest` once the problem is fixed.

This restores the code, not the data.

## Use MySQL instead of SQLite

Data is **not** copied from SQLite to MySQL. Switch before entering real stock.

1. In **Docker → Databases**, create a MySQL 8.4 database named `stock-db` on `stock-network`.
2. On the app's **Container** page, set **Network** to `stock-network` and save.
3. In **Compose File**, add the `DB_*` variables from `compose.mysql.yml` with your credentials.
4. Redeploy. `/healthz` should now show `"database":"mysql"`.

Keep port 3306 closed in the firewall. The containers talk over the private network.

## Back up and restore

Replace `CONTAINER` with the name from `docker ps`, for example `sv-app-10-app-1`.

### SQLite

Back up while the app is running:

```bash
docker exec CONTAINER python -c "
import sqlite3
source = sqlite3.connect('/data/stock.db')
target = sqlite3.connect('/data/backup.db')
source.backup(target)
target.close()"
docker cp CONTAINER:/data/backup.db "./stock-$(date +%F).db"
```

Restore. **This replaces all current data:**

```bash
chmod 644 ./stock-YYYY-MM-DD.db
docker cp ./stock-YYYY-MM-DD.db CONTAINER:/data/restore.db
docker exec CONTAINER python -c "
import sqlite3
source = sqlite3.connect('file:/data/restore.db?mode=ro', uri=True)
target = sqlite3.connect('/data/stock.db')
source.backup(target)
target.close()"
```

### MySQL

ServerAvatar does not include databases made under **Docker → Databases** in its backups.

```bash
read -rsp "Database password: " MYSQL_PWD; echo; export MYSQL_PWD
docker exec -e MYSQL_PWD DB_CONTAINER \
  mysqldump --single-transaction --no-tablespaces -u DB_USERNAME DB_DATABASE > "stock-$(date +%F).sql"
unset MYSQL_PWD
```

Copy backups off the server, and test a restore before you rely on them.

## Troubleshooting

| Problem | Likely cause and fix |
|---|---|
| `unauthorized` when pulling | No registry login. Select the GHCR registry on the **Container** page |
| `denied` when pulling | The token lacks `read:packages`, or is not a classic token |
| `manifest unknown` | The tag does not exist. Check the build in **Actions** |
| `repository name must be lowercase` | Write the image name in lowercase |
| `Set a real value for environment variable` | A required value is empty or still `CHANGE_ME` |
| `port is already allocated` | Another app uses that server port. Change the left number in `ports` |
| `Database not ready` | Check that the app and `stock-db` share a network, and that `DB_HOST` is right |
| Login returns to the login page | Use the `https://` address |
| Products are gone after a redeploy | The `data:/data` volume is missing from the compose file |

Read the log:

```bash
docker logs --tail 40 CONTAINER
```

## Security

- Never commit passwords, tokens or `SECRET_KEY`. If one is pushed, replace it; deleting it in a later commit is not enough.
- The app does not limit login attempts. Use a long password and turn on **Brute-force protection** in the app's **Security** menu.
- Keep the `127.0.0.1:` prefix in `ports`, so the app is only reachable through HTTPS.
- Do not run `docker volume prune` or `docker system prune --volumes`. They can delete stock data.
- There is one shared admin account, and the history does not record who made a change.
