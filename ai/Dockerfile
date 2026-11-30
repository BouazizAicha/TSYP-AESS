# Service IA (règles explicables) du poste de commandement
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY pycommon pycommon
COPY ai ai
CMD ["python", "ai/ai_service.py"]
