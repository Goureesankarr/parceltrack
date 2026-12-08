# ParcelTrack API + dashboard
FROM python:3.14-slim

WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY etl ./etl
COPY db ./db
COPY data ./data

# Run as a normal user, not root
RUN useradd --create-home appuser && chown -R appuser /srv
USER appuser

EXPOSE 8000
# Most hosts tell the app which port to use through $PORT; default to 8000.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
