# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
# ---------- jxc_new 进销存系统 Dockerfile ----------
FROM python:3.11-slim
ARG VERSION=2.7.1-local
ENV JXC_VERSION=${VERSION}

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 系统时区 + 健康检查工具 + psycopg2 运行库
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata curl libpq5 postgresql-client \
 && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone \
 && rm -rf /var/lib/apt/lists/*

COPY jxc_new/requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

# 应用代码
COPY jxc_new/ /app/jxc_new/
# Windows 打包/解压可能丢失可执行位, 显式修正入口脚本权限
RUN chmod +x /app/jxc_new/docker/entrypoint.sh
COPY migrate_to_pg.py /app/migrate_to_pg.py

# 非 root 运行 + 数据目录(静态/上传/备份)
RUN useradd -m -u 10001 appuser \
 && mkdir -p /app/data /app/backups \
 && chown -R appuser:appuser /app
USER appuser

ENV JXC_DB_DSN="" \
    PORT=8899

EXPOSE 8899
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS http://127.0.0.1:${PORT}/api/health || exit 1

ENTRYPOINT ["/app/jxc_new/docker/entrypoint.sh"]
