"""Which files are video, photos or sound. One list, so every part of the organizer agrees."""

from __future__ import annotations

from pathlib import Path

VIDEO = {".mov", ".mxf", ".mp4", ".m4v", ".avi", ".mts", ".m2ts", ".braw", ".r3d", ".crm"}
PHOTOS = {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".gif", ".webp",
          ".cr2", ".cr3", ".arw", ".nef", ".dng", ".raf", ".orf", ".rw2"}
AUDIO = {".wav", ".aif", ".aiff", ".mp3", ".aac", ".m4a", ".flac"}
MEDIA = VIDEO | PHOTOS | AUDIO
SUBTITLES = {".srt", ".vtt", ".ass", ".sbv"}
# Written beside a clip or photo by a camera or an editing program. They say nothing about what was filmed.
HELPERS = {".xml", ".lrv", ".thm", ".xmp"} | SUBTITLES


def extension(filename: str) -> str:
    return Path(filename).suffix.lower()


def format_of(filename: str) -> str | None:
    """Video, Photos or Audio, from the file type alone."""
    ending = extension(filename)
    for name, endings in (("Video", VIDEO), ("Photos", PHOTOS), ("Audio", AUDIO)):
        if ending in endings:
            return name
    return None
