FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# FastAPI and uvicorn come from pyproject.toml; SQLAlchemy, Alembic and psycopg2 from requirements.txt.
COPY requirements.txt pyproject.toml ./
RUN pip install -r requirements.txt

COPY . .
RUN pip install .

EXPOSE 8000

# `alembic upgrade head` is a no-op on a restored dump (already at head) and builds the schema on
# an empty database.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
