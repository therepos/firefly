"""Bank statement import for Firefly III, run as a container next to Firefly (see the repo's docker-compose.yml).

Drop statements into the statements folder. Each run:
  1. finds files not seen before (by SHA-256; files are never moved or changed),
  2. picks the reader that recognises the file (one reader per bank/format, in readers/),
  3. checks the reader's lines add up to the statement's own balances when the statement gives them,
  4. turns card bill payments and wallet top-ups into transfers between your own accounts,
  5. picks a category (your past choices in Firefly, then known merchants, then keywords,
     then, only if switched on, an AI guess),
  6. posts to Firefly III with an external id so nothing is ever added twice.
"""
__version__ = "0.2.0"
