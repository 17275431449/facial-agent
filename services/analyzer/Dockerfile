ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MPLCONFIGDIR=/tmp/matplotlib
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home facial
WORKDIR /app
COPY requirements-runtime.lock ./requirements-runtime.lock
RUN pip install --no-cache-dir --index-url https://mirrors.aliyun.com/pypi/simple/ --require-hashes -r requirements-runtime.lock
# MediaPipe 使用 CPU 时仍需 GLES/EGL 系统库。
RUN apt-get update && apt-get install -y --no-install-recommends libgles2 libegl1 \
    && rm -rf /var/lib/apt/lists/*
COPY facial_agent ./facial_agent
# 此镜像只运行分析接口，页面由独立 Node 服务提供。
RUN rm -rf facial_agent/web
USER facial
ENV FACIAL_FONT_PATH=/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc
EXPOSE 8767
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8767/health/ready', timeout=3)"
CMD ["python", "-m", "facial_agent.api", "--host", "0.0.0.0", "--port", "8767", "--env-file", "/dev/null"]
