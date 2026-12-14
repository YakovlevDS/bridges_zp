# Мости Запоріжжя

Статус проїзду греблею ДніпроГЕС і мостами Запоріжжя. Структура як у schedule-lights-cities:
`scraper.py` (Telegram t.me/s/<канал> + сайти) -> `data/bridges.json` -> PWA `index.html`.
GitHub Actions кожні 10 хв запускає скрейпер і деплоїть на Pages (Settings -> Pages -> Source: GitHub Actions).
Нові джерела: списки `TELEGRAM` та `WEB` у `scraper.py`. Пуші: ntfy-топік `yakovlevds-mosty-zp` (змінна NTFY_TOPIC).
