"""FFmpeg input discovery and PCM conversion."""

import re
import subprocess
import sys


def parse_devices(driver: str, text: str) -> list[str]:
    if driver == "dshow":
        return re.findall(r'"([^"]+)"\s+\(audio\)', text)
    return [
        name
        for name in re.findall(r"^\s*\*?\s*([^\s]+)\s+\[", text, re.M)
        if name != "null"
    ]


def devices() -> tuple[str, list[str]]:
    if sys.platform == "win32":
        driver = "dshow"
        args = ["-list_devices", "true", "-f", driver, "-i", "dummy"]
    else:
        driver = "alsa"
        args = ["-sources", driver]
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", *args], capture_output=True, timeout=10
    )
    return driver, parse_devices(
        driver, (result.stdout + result.stderr).decode(errors="replace")
    )


def command(driver: str, device: str) -> list[str]:
    source = "audio=" + device if driver == "dshow" else device
    return [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-f",
        driver,
        "-i",
        source,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "s16le",
        "pipe:1",
    ]
