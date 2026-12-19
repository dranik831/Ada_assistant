# Ада для Android

Нативный companion-клиент: чат, отправка аудио на компьютер для Whisper и возможность выбрать Аду системным voice assistant (Android Settings → Apps → Default apps → Digital assistant app). Вызов системного помощника открывает приложение; полный hands-free session пока не реализован.

## Сервер

1. Установите и запустите Telegram control bot и включите защищённую HTTPS панель (`CONTROL_WEB_URL`). Мобильные API доступны на том же HTTPS origin.
2. Сгенерируйте длинный случайный секрет (например, `python -c "import secrets; print(secrets.token_urlsafe(48))"`) и задайте `MOBILE_ACCESS_TOKEN` в `config/.env`. Не используйте секрет в открытых сетях без HTTPS и не публикуйте его.
3. Перезапустите control bot. API: `POST /api/mobile/chat` (`{"text":"..."}`) и `POST /api/mobile/voice` (multipart `audio`). Оба endpoint требуют `Authorization: Bearer <MOBILE_ACCESS_TOKEN>`; доступ к модели и инструментам выполняется через существующий канал control bot от имени владельца. Voice endpoint использует текущий модуль voice/Whisper на хосте.

## Сборка

Откройте `android/` в Android Studio и соберите app. В приложении укажите корневой HTTPS URL панели и секрет. Голосовая запись требует разрешения микрофона.

Приложение запрашивает роль `VoiceInteractionService`; доступность выбора зависит от версии/прошивки Android. Требуется Android 8+.
