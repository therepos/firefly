# Bank statement import for Firefly III. Built by .github/workflows/ci-build.yml
# into ghcr.io/therepos/firefly3-import-bankstatement; run from the repo's docker-compose.yml.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends poppler-utils tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir pdfplumber==0.11.4 openpyxl==3.1.5

WORKDIR /app
COPY import_bankstatement/ import_bankstatement/
COPY config.json ./
COPY tests/ tests/
RUN python -I tests/test_pipeline.py >/dev/null \
 && python -I tests/test_readers.py >/dev/null \
 && rm -rf tests \
 && printf '#!/bin/sh\ncd /app && exec python -m import_bankstatement "$@"\n' > /usr/local/bin/import-bankstatement \
 && chmod +x /usr/local/bin/import-bankstatement

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 STATEMENTS_FOLDER=/statements DATA_DIR=/data
VOLUME ["/data"]
CMD ["import-bankstatement", "serve"]
