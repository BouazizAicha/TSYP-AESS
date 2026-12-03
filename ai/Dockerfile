# Service IA (règles explicables) du poste de commandement, et ONA simulée (service sim)
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY pycommon pycommon
COPY ai ai
# Même image pour l'ONA simulée (service sim)
COPY mock mock
CMD ["python", "ai/ai_service.py"]
