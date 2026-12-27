# YouTube Downloader

Качает ролики с YouTube пачками. Ссылки кладёшь в `urls.txt` — скрипт скачивает по порядку и проверяет, что файл реально появился на диске.

Для каждой ссылки можно выбрать: **видео** или сразу **mp3 для машины**.

## Установка

Нужны Python 3.10+, `ffmpeg`, JavaScript runtime для YouTube (`deno`) и зависимости:

```bash
cd /home/kot9/youTubeDownload
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

`deno` должен быть доступен скрипту. Подойдёт установка в `~/.deno/bin/deno`.
Без JS runtime YouTube часто отвечает `HTTP Error 403: Forbidden`.

Запускай через `.venv/bin/python` — там актуальный `yt-dlp`.

## Быстрый старт

1. Открой `urls.txt` и добавь ссылки — **по одной на строку**:

```text
# видео (по умолчанию)
https://www.youtube.com/watch?v=xxxx
video https://youtu.be/yyyy

# сразу аудио для магнитолы
audio https://www.youtube.com/watch?v=zzzz
https://youtu.be/aaaa audio
https://youtu.be/bbbb | audio
```

2. Запусти:

```bash
.venv/bin/python download.py
```

3. Результат:
   - видео → `downloads/video/`
   - mp3 → `downloads/audio/` (удобно копировать на флешку в машину)
   - успешные ссылки → `done.txt` (и пропадают из `urls.txt`)
   - неудачные → `failed.txt` (и остаются в `urls.txt`)

Неудачные можно докачать повторным запуском той же команды.

## Как пометить аудио

Любой из вариантов работает:

| Строка в `urls.txt` | Что скачается |
|---------------------|----------------|
| `https://youtu.be/ID` | видео 1080p |
| `video https://youtu.be/ID` | видео |
| `audio https://youtu.be/ID` | mp3 |
| `https://youtu.be/ID audio` | mp3 |
| `https://youtu.be/ID \| audio` | mp3 |

По умолчанию аудио: **mp3, 192 kbps** — это нормально играет в большинстве машин.

## Примеры

```bash
# очередь из urls.txt, строго по порядку
.venv/bin/python download.py

# видео 720p
.venv/bin/python download.py -q 720

# 3 загрузки параллельно
.venv/bin/python download.py -w 3

# одна ссылка сразу в mp3
.venv/bin/python download.py --audio "https://www.youtube.com/watch?v=xxxx"

# одна ссылка как видео
.venv/bin/python download.py "https://www.youtube.com/watch?v=xxxx"
```

## Опции

| Опция | Описание | По умолчанию |
|-------|----------|--------------|
| `-f`, `--file` | Файл со списком URL | `urls.txt` |
| `-o`, `--output` | Корневая папка | `./downloads` |
| `-q`, `--quality` | `best` / `1080` / `720` / `480` | `1080` |
| `-w`, `--workers` | Сколько качать одновременно | `1` |
| `--audio` | CLI-ссылки качать как аудио | выкл. |
| `--audio-format` | Формат аудио | `mp3` |
| `--audio-quality` | Битрейт kbps | `192` |
| `--keep-queue` | Не удалять успешные ссылки из `urls.txt` | выкл. |
| `--cookies-from-browser` | Cookies из браузера (`chrome`, `firefox` …) | выкл. |
| `--cookies` | Файл `cookies.txt` | `./cookies.txt`, если есть |
| `--no-cookie-retry` | Не повторять 18+ ролики с cookies браузера | выкл. |

## Файлы проекта

| Файл / папка | Назначение |
|--------------|------------|
| `urls.txt` | Очередь ссылок |
| `done.txt` | Успешно скачанные |
| `failed.txt` | Ссылки с ошибкой |
| `downloads/video/` | Готовые видео |
| `downloads/audio/` | Готовые mp3 |
| `download.py` | Скрипт |

Ролики с возрастным ограничением скрипт сначала качает как обычно, а если YouTube просит вход — повторяет с cookies из Chrome/Firefox.

## Если YouTube перестал качаться

```bash
.venv/bin/pip install -U "yt-dlp[default]"
```

Проверь, что находится Deno:

```bash
~/.deno/bin/deno --version
```

Если ошибка `HTTP Error 403: Forbidden`, почти всегда нет рабочего JS runtime или устарел `yt-dlp`.
