# ---------------------------------------------------------------------------
# Этап «tailwind»: программа сборки стилей Tailwind CSS (один файл, без Node.js).
# Версия закреплена, файл проверяется по контрольной сумме с GitHub —
# подменённая программа не пройдёт проверку и сборка остановится.
# Этот же этап запускает контейнер «tailwind» в docker-compose (пересборка при правках).
# ---------------------------------------------------------------------------
FROM debian:bookworm-slim AS tailwind

ARG TAILWIND_VERSION=v4.3.5
# Архитектура процессора: amd64 (обычный сервер) или arm64 (Mac на Apple Silicon).
ARG TARGETARCH

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) file=tailwindcss-linux-x64;   sum=e47695cee3f0d90623a91f3939b08bdee610eb5ad99340adff9d4145b284d6cc ;; \
      arm64) file=tailwindcss-linux-arm64; sum=ffcd0d21dbd7c605dc12743ff0c0b47debc963c86b399674084c1c8f2c96ecad ;; \
      *) echo "Неизвестная архитектура: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /usr/local/bin/tailwindcss \
      "https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSION}/${file}"; \
    echo "${sum}  /usr/local/bin/tailwindcss" | sha256sum -c -; \
    chmod +x /usr/local/bin/tailwindcss

WORKDIR /app

# ---------------------------------------------------------------------------
# Этап «css»: собирает готовый сжатый static/css/app.css для образа.
# Tailwind читает шаблоны и оставляет в CSS только используемые классы.
# ---------------------------------------------------------------------------
FROM tailwind AS css

COPY static/css/src static/css/src
COPY static/fonts static/fonts
COPY static/img static/img
COPY static/js static/js
COPY templates templates
COPY apps apps
RUN tailwindcss -i static/css/src/app.css -o static/css/app.css --minify

# ---------------------------------------------------------------------------
# Образ приложения: Python 3.12 в облегчённой версии Debian.
# ---------------------------------------------------------------------------
FROM python:3.12-slim

# Не создавать файлы .pyc, сразу выводить логи (без буфера), не кэшировать pip.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Отдельный пользователь без прав администратора: если в приложении
# найдётся уязвимость, взломщик не получит root внутри контейнера.
RUN useradd --create-home --uid 1000 app

# Сначала только зависимости: Docker закэширует этот слой
# и не будет переустанавливать библиотеки при каждой правке кода.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY --chown=app:app . .
# Готовые стили из этапа «css».
COPY --from=css --chown=app:app /app/static/css/app.css static/css/app.css

USER app

EXPOSE 8000

# Для разработки. Продакшен-команду (gunicorn) зададим на этапе 10.
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
