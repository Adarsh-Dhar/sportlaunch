FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY sportlaunch ./sportlaunch

# Migrations run at container start so schema always matches the image.
CMD ["sh", "-c", "python -m sportlaunch migrate && python -m sportlaunch.email_worker"]
