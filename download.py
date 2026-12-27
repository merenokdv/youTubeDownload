#!/usr/bin/env python3
"""Download YouTube URLs from a queue file as video or car-ready audio."""

from __future__ import annotations

import argparse
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from yt_dlp import YoutubeDL

QUALITY_PRESETS = {
    "best": "bestvideo*+bestaudio/best",
    "1080": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
    "720": "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
    "480": "bestvideo[height<=480]+bestaudio/best[height<=480]/best",
    "audio": "bestaudio/best",
}

DEFAULT_QUEUE = Path("urls.txt")
DEFAULT_DONE = Path("done.txt")
DEFAULT_FAILED = Path("failed.txt")
MIN_FILE_BYTES = 10_000
AUDIO_TOKENS = {"audio", "mp3", "a", "звук", "аудио"}
VIDEO_TOKENS = {"video", "vid", "v", "видео"}
SKIP_SUFFIXES = {".part", ".ytdl", ".temp", ".tmp"}


@dataclass(frozen=True)
class QueueItem:
    url: str
    mode: str  # "video" or "audio"
    raw: str

    @property
    def key(self) -> tuple[str, str]:
        return (self.url, self.mode)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Качает ссылки из urls.txt как видео или сразу как mp3 для машины.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Как пользоваться:
  1. Добавь ссылки в urls.txt:
       https://youtu.be/xxxx              # видео
       audio https://youtu.be/yyyy        # сразу mp3
  2. Запусти:  .venv/bin/python download.py
  3. Видео → downloads/video/ , аудио → downloads/audio/

Примеры:
  %(prog)s
  %(prog)s -q 720
  %(prog)s -w 3
  %(prog)s --audio https://youtu.be/xxxx
  %(prog)s https://youtu.be/xxxx
""",
    )
    parser.add_argument("urls", nargs="*", help="URL напрямую (опционально)")
    parser.add_argument(
        "-f",
        "--file",
        type=Path,
        default=DEFAULT_QUEUE,
        help=f"Файл-очередь (default: {DEFAULT_QUEUE})",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("downloads"),
        help="Корневая папка (default: ./downloads)",
    )
    parser.add_argument(
        "-q",
        "--quality",
        choices=("best", "1080", "720", "480"),
        default="1080",
        help="Качество видео (default: 1080)",
    )
    parser.add_argument(
        "-w",
        "--workers",
        type=int,
        default=1,
        help="Параллельных загрузок (default: 1 = строго по порядку)",
    )
    parser.add_argument(
        "--audio-format",
        default="mp3",
        help="Формат аудио (default: mp3 — нормально играет в машине)",
    )
    parser.add_argument(
        "--audio-quality",
        default="192",
        help="Битрейт аудио kbps (default: 192)",
    )
    parser.add_argument(
        "--audio",
        action="store_true",
        help="Все CLI-ссылки качать как аудио (очередь всё равно смотрит пометку в файле)",
    )
    parser.add_argument(
        "--keep-queue",
        action="store_true",
        help="Не трогать urls.txt после скачивания",
    )
    return parser.parse_args()


def parse_queue_line(line: str, default_mode: str = "video") -> QueueItem | None:
    """Parse one queue line into url + mode.

    Supported:
      URL
      audio URL
      URL audio
      URL | audio
      audio: URL
    """
    raw = line.rstrip("\n")
    text = line.strip()
    if not text or text.startswith("#"):
        return None

    mode = default_mode
    url = text

    if "|" in text:
        left, right = [part.strip() for part in text.split("|", 1)]
        if right.lower() in AUDIO_TOKENS | VIDEO_TOKENS:
            url = left
            mode = "audio" if right.lower() in AUDIO_TOKENS else "video"
        elif left.lower() in AUDIO_TOKENS | VIDEO_TOKENS:
            url = right
            mode = "audio" if left.lower() in AUDIO_TOKENS else "video"
    else:
        parts = text.split()
        if len(parts) >= 2:
            first = parts[0].lower().rstrip(":")
            last = parts[-1].lower().rstrip(":")
            if first in AUDIO_TOKENS | VIDEO_TOKENS:
                mode = "audio" if first in AUDIO_TOKENS else "video"
                url = " ".join(parts[1:])
            elif last in AUDIO_TOKENS | VIDEO_TOKENS:
                mode = "audio" if last in AUDIO_TOKENS else "video"
                url = " ".join(parts[:-1])

    url = url.strip()
    if not url.startswith(("http://", "https://")):
        return None
    return QueueItem(url=url, mode=mode, raw=raw if raw.strip() else text)


def read_queue_items(path: Path, default_mode: str = "video") -> list[QueueItem]:
    if not path.is_file():
        return []
    items: list[QueueItem] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        item = parse_queue_line(line, default_mode=default_mode)
        if item:
            items.append(item)
    return items


def unique_preserve(items: list[QueueItem]) -> list[QueueItem]:
    seen: set[tuple[str, str]] = set()
    out: list[QueueItem] = []
    for item in items:
        if item.key not in seen:
            seen.add(item.key)
            out.append(item)
    return out


def load_items(args: argparse.Namespace) -> list[QueueItem]:
    items: list[QueueItem] = []
    if args.file.is_file():
        items.extend(read_queue_items(args.file))
    elif args.file != DEFAULT_QUEUE:
        raise SystemExit(f"Файл не найден: {args.file}")

    cli_mode = "audio" if args.audio else "video"
    for url in args.urls:
        parsed = parse_queue_line(url, default_mode=cli_mode)
        if parsed:
            items.append(parsed)
        elif url.startswith(("http://", "https://")):
            items.append(QueueItem(url=url, mode=cli_mode, raw=url))
    return unique_preserve(items)


def append_line(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line.rstrip() + "\n")


def rewrite_queue(path: Path, remaining_raw: list[str]) -> None:
    """Rewrite queue file, keeping header comments if present."""
    header: list[str] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("#") or not line.strip():
                header.append(line)
            else:
                break
        while header and header[-1].strip() == "":
            header.pop()
        if header:
            header.append("")

    body = "\n".join(remaining_raw)
    text = "\n".join(header)
    if body:
        text = f"{text}\n{body}\n" if text else f"{body}\n"
    elif text:
        text = text + "\n"
    else:
        text = ""
    path.write_text(text, encoding="utf-8")


def mode_output_dir(root: Path, mode: str) -> Path:
    return root / ("audio" if mode == "audio" else "video")


def build_ydl_opts(args: argparse.Namespace, mode: str) -> dict:
    out_dir = mode_output_dir(args.output, mode)
    out_dir.mkdir(parents=True, exist_ok=True)

    if mode == "audio":
        return {
            "format": QUALITY_PRESETS["audio"],
            "outtmpl": str(out_dir / "%(title)s [%(id)s].%(ext)s"),
            "noplaylist": True,
            "ignoreerrors": False,
            "retries": 5,
            "fragment_retries": 5,
            "concurrent_fragment_downloads": 4,
            "quiet": True,
            "no_warnings": True,
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": args.audio_format,
                    "preferredquality": str(args.audio_quality),
                }
            ],
        }

    return {
        "format": QUALITY_PRESETS[args.quality],
        "outtmpl": str(out_dir / "%(title)s [%(id)s].%(ext)s"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "ignoreerrors": False,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "quiet": True,
        "no_warnings": True,
    }


def find_downloaded_file(output_dir: Path, video_id: str, mode: str, audio_format: str) -> Path | None:
    """Find a non-empty downloaded file by YouTube id in the filename."""
    if not video_id or not output_dir.is_dir():
        return None
    pattern = re.compile(rf"\[{re.escape(video_id)}\]\.[^.]+$", re.IGNORECASE)
    audio_ext = f".{audio_format.lstrip('.').lower()}"
    candidates: list[Path] = []
    for path in output_dir.iterdir():
        if not path.is_file():
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        if not pattern.search(path.name) or path.stat().st_size < MIN_FILE_BYTES:
            continue
        if mode == "audio" and path.suffix.lower() != audio_ext:
            continue
        candidates.append(path)
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_size)


def extract_video_id(url: str, info: dict | None) -> str:
    if info and info.get("id"):
        return str(info["id"])
    match = re.search(r"(?:v=|/shorts/|youtu\.be/)([A-Za-z0-9_-]{11})", url)
    return match.group(1) if match else ""


def download_one(item: QueueItem, opts: dict, output_dir: Path, audio_format: str) -> dict:
    """Download one queue item and verify the file exists on disk."""
    result = {
        "url": item.url,
        "mode": item.mode,
        "raw": item.raw,
        "ok": False,
        "title": "",
        "path": None,
        "error": "",
        "video_id": "",
    }
    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(item.url, download=True)
        video_id = extract_video_id(item.url, info if isinstance(info, dict) else None)
        title = (info or {}).get("title") if isinstance(info, dict) else None
        result["video_id"] = video_id
        result["title"] = title or item.url

        found = find_downloaded_file(output_dir, video_id, item.mode, audio_format)
        if found is None:
            result["error"] = (
                "скачивание прошло без ошибки, но файл на диске не найден / слишком маленький"
            )
            return result

        result["ok"] = True
        result["path"] = found
        return result
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)
        video_id = extract_video_id(item.url, None)
        result["video_id"] = video_id
        found = (
            find_downloaded_file(output_dir, video_id, item.mode, audio_format)
            if video_id
            else None
        )
        if found is not None:
            result["ok"] = True
            result["path"] = found
            result["title"] = found.stem
            result["error"] = ""
        return result


def print_result(index: int, total: int, result: dict) -> None:
    prefix = f"[{index}/{total}]"
    kind = "AUDIO" if result["mode"] == "audio" else "VIDEO"
    if result["ok"]:
        size_mb = result["path"].stat().st_size / (1024 * 1024)
        print(f"{prefix} OK   {kind}  {result['title']}")
        print(f"         файл: {result['path']} ({size_mb:.1f} MB)")
    else:
        print(f"{prefix} FAIL {kind}  {result['url']}")
        print(f"         {result['error']}")


def format_done_line(item: QueueItem) -> str:
    if item.mode == "audio":
        return f"audio {item.url}"
    return item.url


def main() -> int:
    args = parse_args()
    if args.workers < 1:
        print("Workers must be >= 1", file=sys.stderr)
        return 1

    items = load_items(args)
    if not items:
        print(
            f"Очередь пуста. Добавь ссылки в {args.file} "
            "(по одной на строку; для mp3 напиши: audio URL) "
            "или передай URL аргументом.",
            file=sys.stderr,
        )
        return 1

    manage_queue = args.file.is_file() and not args.keep_queue
    workers = min(args.workers, len(items))
    video_n = sum(1 for item in items if item.mode == "video")
    audio_n = sum(1 for item in items if item.mode == "audio")

    print(f"В очереди : {len(items)}  (видео {video_n}, аудио {audio_n})")
    print(f"Качество  : {args.quality}")
    print(f"Аудио     : {args.audio_format} {args.audio_quality}k")
    print(f"Потоки    : {workers}{' (по порядку)' if workers == 1 else ''}")
    print(f"Папка     : {args.output.resolve()}")
    print(f"Очередь   : {args.file.resolve()}")
    print("-" * 50)

    results: list[dict] = []

    def run_item(item: QueueItem) -> dict:
        opts = build_ydl_opts(args, item.mode)
        out_dir = mode_output_dir(args.output, item.mode)
        return download_one(item, opts, out_dir, args.audio_format)

    if workers == 1:
        for i, item in enumerate(items, start=1):
            kind = "аудио" if item.mode == "audio" else "видео"
            print(f"[{i}/{len(items)}] качаю {kind}...")
            result = run_item(item)
            print_result(i, len(items), result)
            results.append(result)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(run_item, item): (i, item)
                for i, item in enumerate(items, start=1)
            }
            finished: dict[int, dict] = {}
            for future in as_completed(futures):
                i, _item = futures[future]
                result = future.result()
                finished[i] = result
                print_result(i, len(items), result)
            results = [finished[i] for i in range(1, len(items) + 1)]

    ok_items = [items[i] for i, r in enumerate(results) if r["ok"]]
    fail_results = [r for r in results if not r["ok"]]

    for item in ok_items:
        append_line(DEFAULT_DONE, format_done_line(item))
    for result in fail_results:
        append_line(DEFAULT_FAILED, result["raw"].strip() or result["url"])

    if manage_queue:
        ok_keys = {item.key for item in ok_items}
        remaining: list[str] = []
        for line in args.file.read_text(encoding="utf-8").splitlines():
            parsed = parse_queue_line(line)
            if parsed is None:
                # comments/blank handled by rewrite header; leftover junk kept
                if line.strip() and not line.strip().startswith("#"):
                    remaining.append(line)
                continue
            if parsed.key not in ok_keys:
                remaining.append(line)
        rewrite_queue(args.file, remaining)

    print("-" * 50)
    print(f"Проверка: {len(ok_items)}/{len(items)} скачались и лежат на диске")
    if ok_items:
        print(f"  done.txt   ← {len(ok_items)}")
    if fail_results:
        print(f"  failed.txt ← {len(fail_results)}")
        for r in fail_results:
            print(f"    - {r['url']}")
            print(f"      {r['error']}")
    if manage_queue:
        left = len(read_queue_items(args.file))
        print(f"  urls.txt   ← осталось в очереди: {left}")

    return 0 if not fail_results else 1


if __name__ == "__main__":
    raise SystemExit(main())
