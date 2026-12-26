#!/bin/bash
# Daily backup of the restaurant bot data and the n8n data to Cloud Storage.
# Runs from cron every night at 03:17:
#   17 3 * * * /home/liran_martfel/backup.sh >> /home/liran_martfel/backup.log 2>&1
set -e
export PATH=/usr/local/bin:/usr/bin:/bin
BOT=/home/liran_martfel/Final-Project/Assignment_4_Restaurant_AI_Agent
BUCKET=gs://liran-restaurant-backups
DAY=$(date +%Y-%m-%d)
TMP=$(mktemp -d)

# A safe copy of the bot database, even while the bot is writing to it.
python3 -c "import sqlite3; sqlite3.connect('$BOT/my_restaurant.sqlite').backup(sqlite3.connect('$TMP/my_restaurant.sqlite'))"

# A safe copy of the n8n database (workflows; credentials stay encrypted).
N8N_DB="$(docker volume inspect n8n_n8n_data -f '{{.Mountpoint}}')/database.sqlite"
sudo python3 -c "import sqlite3; sqlite3.connect('$N8N_DB').backup(sqlite3.connect('$TMP/n8n_database.sqlite'))"

gcloud storage cp "$TMP"/* "$BUCKET/$DAY/"
sudo rm -rf "$TMP"
echo "$(date '+%Y-%m-%d %H:%M') backup OK"
