FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py ./
COPY src ./src
COPY static ./static
COPY components ./components
COPY .streamlit ./.streamlit

ENV STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    SHOPPING_DATA_DIR=/data

EXPOSE 8501

# Persist DB + uploads on mounted volume at /data
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]
