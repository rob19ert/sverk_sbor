# Образ приложения: Python 3.12 в облегчённой версии Debian.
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

USER app

EXPOSE 8000

# Для разработки. Продакшен-команду (gunicorn) зададим на этапе 10.
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
