FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MYBOT_DATA_DIR=/data \
    MYBOT_BROWSER_DIR=/data/browser \
    BROWSER_HEADLESS=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt \
    && python -m playwright install --with-deps chromium

COPY . .

RUN mkdir -p /data/browser

EXPOSE 8800
CMD ["python", "-u", "web_app.py", "--no-browser", "--port", "8800"]
