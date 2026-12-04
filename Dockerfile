FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi<0.130" "uvicorn<0.40"
COPY quarry ./quarry
ENV QUARRY_SERVICE=1 QUARRY_DB=/app/var/quarry.db
RUN mkdir -p /app/var /app/data && python -c "from quarry import guard; guard.ensure_db()"
EXPOSE 8000
CMD ["uvicorn", "quarry.api:app", "--host", "0.0.0.0", "--port", "8000"]
