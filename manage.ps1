# Короткие команды для работы с проектом.
# Пример: .\manage.ps1 up
param([string]$Command = "help")

switch ($Command) {
    "up"              { docker compose up -d --build }                               # запустить базу и сайт в фоне
    "down"            { docker compose down }                                        # остановить (данные базы сохраняются)
    "logs"            { docker compose logs -f web }                                 # смотреть логи сайта (выход: Ctrl+C)
    "css-logs"        { docker compose logs -f tailwind }                            # логи сборщика стилей Tailwind
    "migrate"         { docker compose exec web python manage.py migrate }           # применить миграции к базе
    "makemigrations"  { docker compose exec web python manage.py makemigrations }    # создать миграции после правки моделей
    "createsuperuser" { docker compose exec web python manage.py createsuperuser }   # создать администратора
    "shell"           { docker compose exec web python manage.py shell }             # консоль Python внутри проекта
    "test"            { docker compose exec web python manage.py test }              # запустить тесты
    "check"           { docker compose exec web python manage.py check }             # проверить проект на ошибки
    "check-deploy" {
        # Проверка безопасности с настройками сервера (prod). Для проверки
        # создаётся временный случайный ключ; он нигде не сохраняется.
        # Адрес портала — условный: настоящий будет задан в .env на сервере.
        $key = (docker compose exec -T web python -c "import secrets; print(secrets.token_urlsafe(50))").Trim()
        docker compose exec -e DJANGO_SETTINGS_MODULE=config.settings.prod -e "DJANGO_SECRET_KEY=$key" -e "PORTAL_URL=https://portal.example.local" web python manage.py check --deploy
    }
    default {
        Write-Host "Команды: up, down, logs, css-logs, migrate, makemigrations, createsuperuser, shell, test, check, check-deploy"
        Write-Host "Пример:  .\manage.ps1 up"
    }
}
