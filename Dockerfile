FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi>=0.115,<0.130" "uvicorn>=0.30,<0.40"
COPY quarry ./quarry
ENV QUARRY_SERVICE=1 QUARRY_DB=/app/var/quarry.db PYTHONDONTWRITEBYTECODE=1
RUN useradd --uid 10001 --no-create-home quarry \
 && mkdir -p /app/var /app/data \
 && python -c "from quarry import guard; guard.ensure_db()" \
 && chown quarry /app/var
USER quarry
VOLUME /app/var
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
CMD ["uvicorn", "quarry.api:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20"]
