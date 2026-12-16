# Испанский для падела · монтаж для YouTube

Команды выполняются из корня проекта. Нужны Python 3.10+, NumPy, pyloudnorm, Pillow 9.2+ и FFmpeg с ffprobe, libass, libx264, libmp3lame и AAC.

Подготовьте вне репозитория проверенные фрагменты `release_cache/*_trim.wav` (PCM 16 бит, 24 кГц, моно) и утверждённый фон `bg.yuv` (один кадр 1920×1080, yuv420p, 3 110 400 байт). Для исходного оформления укажите через `--font-dir` каталог с `Inter_400Regular.ttf` и `Inter_700Bold.ttf` либо `Inter-Regular.ttf` и `Inter-Bold.ttf`. Без этого параметра Pillow ищет установленные Inter, DejaVu Sans, Liberation Sans и Arial в порядке предпочтения. При замене шрифта могут измениться переносы строк.

Сначала проверьте наличие WAV, размер фона и доступность шрифтов. Вторая команда собирает выбранные видео.

```bash
python -m youtube.render --cache-dir ../release_cache --background ../bg.yuv --only 1,3-5 --check-only
python -m youtube.render --cache-dir ../release_cache --background ../bg.yuv --only 1,3-5 --out-dir dist_youtube
```

Уберите `--only`, чтобы собрать уроки 1–26. Бонус исключён. Запись голоса и публикация не запускаются.

Звук и позиции реплик рассчитывает `assemble_verified.py`. Карточки используют переводы из `translation_cards.json`. В `dist_youtube` для каждого урока сохраняются видео `Padel_ES_01.mp4` (1080p, 25 кадров/с, H.264, AAC моно), субтитры `lesson01.ass` и таймкоды `lesson01.json`. При повторном запуске одноимённые файлы заменяются после проверки видео.

Запуск тестов без звуковых файлов и кодирования — `python -m unittest tests.test_youtube`.
