# SITREP scan-to-CAD worker. Needs ~2 GB RAM; more CPU cores = faster OCR.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY worker.py .
COPY converter/ converter/
ENV PYTHONUNBUFFERED=1
CMD ["python3", "worker.py"]
