"""Bounded metadata-only AV introspection on an already-open regular FD."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from .media import MediaError

MAX_OUTPUT = 65536
MAX_HEADER = 4096


def _ebml_vint(data, pos, *, identifier=False):
    if pos >= len(data) or data[pos] == 0:
        raise ValueError("Invalid EBML header")
    first = data[pos]
    width = 9 - first.bit_length()
    if width > (4 if identifier else 8) or pos + width > len(data):
        raise ValueError("Invalid EBML header")
    value = int.from_bytes(data[pos : pos + width], "big")
    if not identifier:
        value ^= 1 << (7 * width)
        if value == (1 << (7 * width)) - 1:
            raise ValueError("Unknown EBML size")
    return value, pos + width


def _is_webm(head):
    """Strictly parse only the bounded EBML header's unique DocType."""
    try:
        root, pos = _ebml_vint(head, 0, identifier=True)
        length, pos = _ebml_vint(head, pos)
        end = pos + length
        if root != 0x1A45DFA3 or end > len(head):
            return False
        doc_types = []
        while pos < end:
            item, pos = _ebml_vint(head, pos, identifier=True)
            length, pos = _ebml_vint(head, pos)
            if pos + length > end:
                return False
            if item == 0x4282:
                doc_types.append(head[pos : pos + length])
            pos += length
        return doc_types == [b"webm"]
    except ValueError:
        return False


@dataclass(frozen=True)
class AVInfo:
    mime: str
    width: int | None
    height: int | None
    duration_ms: int
    metadata_version: int = 2


@dataclass(frozen=True)
class BoundedAVProbe:
    max_duration_ms: int
    max_pixels: int
    timeout_seconds: int

    def __post_init__(self):
        if (
            type(self.max_duration_ms) is not int
            or not 1 <= self.max_duration_ms <= 2**63 - 1
            or type(self.max_pixels) is not int
            or not 1 <= self.max_pixels <= 2**31 - 1
            or type(self.timeout_seconds) is not int
            or not 1 <= self.timeout_seconds <= 10
        ):
            raise ValueError("Explicit bounded AV probe limits required")

    def inspect(self, file, *, kind, declared_mime):
        """No paths, user URLs, shell, tags, decoders outside allowlist, or network.

        ffprobe's seekable fd: protocol reads inherited stdin only. A fixed
        prlimit wrapper bounds CPU, address space, descriptors and output
        without unsafe preexec_fn in an async threaded service.
        """
        if kind not in ("video", "audio"):
            raise MediaError("invalid_media")
        try:
            fd = file.fileno()
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise MediaError("invalid_media")
        except (OSError, ValueError):
            raise MediaError("invalid_media") from None
        try:
            file.flush()
            # Invalidate any Python read-ahead buffer before passing stdin.
            file.seek(0, os.SEEK_END)
            file.seek(0, os.SEEK_SET)
            os.lseek(fd, 0, os.SEEK_SET)
            head = os.read(fd, MAX_HEADER)
            os.lseek(fd, 0, os.SEEK_SET)
            with tempfile.TemporaryFile() as output:
                args = [
                    "/usr/bin/prlimit",
                    "--as=805306368",
                    "--cpu=3",
                    "--fsize=65536",
                    "--nofile=32",
                    "--core=0",
                    "--",
                    "/usr/bin/ffprobe",
                    "-v",
                    "error",
                    "-max_alloc",
                    "67108864",
                    "-protocol_whitelist",
                    "fd",
                    "-format_whitelist",
                    "mov,mp4,m4a,3gp,3g2,mj2,wav,mp3,flac,ogg,matroska,webm",
                    "-probesize",
                    "8388608",
                    "-analyzeduration",
                    "5000000",
                    "-max_streams",
                    "8",
                    "-show_entries",
                    "format=format_name,duration:stream=codec_type,codec_name,width,height:stream_disposition=attached_pic",
                    "-of",
                    "json",
                    "fd:",
                ]
                proc = subprocess.run(
                    args,
                    stdin=file,
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    env={"PATH": "/usr/bin", "LANG": "C", "LC_ALL": "C"},
                    cwd="/",
                    timeout=self.timeout_seconds,
                )
                if proc.returncode != 0:
                    raise MediaError("invalid_media")
                output.seek(0)
                raw = output.read(MAX_OUTPUT + 1)
                if len(raw) > MAX_OUTPUT:
                    raise MediaError("invalid_media")
            info = json.loads(raw)
            fmt = info["format"]
            duration = Decimal(fmt["duration"])
            if (
                not duration.is_finite()
                or duration <= 0
                or duration > Decimal(self.max_duration_ms) / 1000
            ):
                raise MediaError("invalid_media")
            duration_ms = int((duration * 1000).to_integral_value(rounding=ROUND_CEILING))
            streams = info["streams"]
            video = [
                s
                for s in streams
                if s.get("codec_type") == "video"
                and not s.get("disposition", {}).get("attached_pic")
            ]
            audio = [s for s in streams if s.get("codec_type") == "audio"]
            if kind == "video":
                if len(video) != 1:
                    raise MediaError("invalid_media")
                width, height = video[0]["width"], video[0]["height"]
                if (
                    type(width) is not int
                    or type(height) is not int
                    or min(width, height) <= 0
                    or width * height > self.max_pixels
                ):
                    raise MediaError("invalid_media")
            else:
                if video or not audio:
                    raise MediaError("invalid_media")
                width = height = None
            format_name = fmt["format_name"]
            if "mov" in format_name.split(",") and len(head) >= 12 and head[4:8] == b"ftyp":
                brand = head[8:12]
                if brand == b"qt  " and kind == "video":
                    mime = "video/quicktime"
                elif brand in {
                    b"isom",
                    b"iso2",
                    b"iso4",
                    b"iso5",
                    b"iso6",
                    b"mp41",
                    b"mp42",
                    b"avc1",
                    b"M4A ",
                    b"M4V ",
                    b"dash",
                }:
                    mime = "video/mp4" if kind == "video" else "audio/mp4"
                else:
                    raise MediaError("invalid_media")
            elif (
                format_name == "ogg"
                and kind == "audio"
                and all(s.get("codec_name") == "opus" for s in audio)
            ):
                mime = "audio/ogg"
            elif "webm" in format_name.split(",") and _is_webm(head):
                if any(s.get("codec_name") not in {"vp8", "vp9", "av1"} for s in video) or any(
                    s.get("codec_name") not in {"opus", "vorbis"} for s in audio
                ):
                    raise MediaError("invalid_media")
                mime = "video/webm" if kind == "video" else "audio/webm"
            elif kind == "audio" and format_name in {"wav", "mp3", "flac"}:
                mime = {"wav": "audio/wav", "mp3": "audio/mpeg", "flac": "audio/flac"}[format_name]
            else:
                raise MediaError("invalid_media")
            alias = {
                "audio/x-wav": "audio/wav",
                "audio/wave": "audio/wav",
                "audio/x-flac": "audio/flac",
                "audio/mp3": "audio/mpeg",
                "audio/x-m4a": "audio/mp4",
                "audio/opus": "audio/ogg",
                "audio/x-ogg": "audio/ogg",
            }
            if alias.get(declared_mime, declared_mime) not in (mime, "application/octet-stream"):
                raise MediaError("invalid_media")
            return AVInfo(mime, width, height, duration_ms)
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            InvalidOperation,
            subprocess.TimeoutExpired,
        ):
            raise MediaError("invalid_media") from None
        finally:
            file.seek(0, os.SEEK_END)
            file.seek(0, os.SEEK_SET)
            os.lseek(fd, 0, os.SEEK_SET)
