FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1
ENV PORT=8001

# Install required system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils \
    libglib2.0-0 \
    libgl1 \
    libjpeg-dev \
    zlib1g-dev \
    libtiff6 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Azure expects this
EXPOSE 8080

# Run app on Azure port
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT}"]