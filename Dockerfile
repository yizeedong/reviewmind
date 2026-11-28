# ReviewMind 后端镜像（web_api + agent_v3）
# 构建：docker build -t reviewmind-api .
# 运行：docker run --rm -p 8000:8000 --env-file .env -v "$PWD/olist.db:/app/olist.db:ro" reviewmind-api
FROM python:3.11-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# olist.db 建议挂卷（95MB，且便于换库），镜像里也带一份保证能单跑
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status==200 else 1)"

CMD ["python", "-m", "uvicorn", "web_api:app", "--host", "0.0.0.0", "--port", "8000"]
