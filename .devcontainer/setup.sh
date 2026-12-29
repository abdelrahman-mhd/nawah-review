#!/usr/bin/env bash
# تجهيز مرة واحدة: بايثون + PostgreSQL داخل الحاوية.
set -e
cd "$(dirname "$0")/../backend"
sudo apt-get update -qq
sudo apt-get install -y -qq postgresql postgresql-contrib >/dev/null
pip install --quiet -r deploy/requirements.txt
echo "✅ التجهيز خلص."
