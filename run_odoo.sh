#!/bin/bash
# Simple wrapper to run Odoo locally for pepperoniHq

set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
DB_NAME="pepperoni_dev_local"
PORT="8069"

cd "$PROJECT_DIR"
source env/bin/activate

python -m odoo \
    -d "$DB_NAME" \
    --addons-path=odoo/addons,custom_addons \
    --db-filter=^${DB_NAME}$ \
    --http-interface=127.0.0.1 \
    --http-port="$PORT" \
    --dev=xml \
    --max-cron-threads=0 \
    "$@"
