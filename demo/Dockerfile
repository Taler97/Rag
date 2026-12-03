FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY demo ./demo
RUN pip install --no-cache-dir fastapi uvicorn httpx
EXPOSE 8085
CMD ["uvicorn", "demo.app:app", "--host", "0.0.0.0", "--port", "8085"]
