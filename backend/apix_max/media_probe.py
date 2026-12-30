"""Bounded local metadata probe; never guesses duration from user-supplied JSON."""
from decimal import Decimal,InvalidOperation
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

def duration_us(data:bytes,kind:str)->int|None:
    if kind not in ('audio','video') or not shutil.which('ffprobe'):
        return None
    try:
        with tempfile.TemporaryDirectory(prefix='apix-max-probe-') as name:
            path=Path(name)/'input'
            path.write_bytes(data)
            return duration_us_path(path,kind)
    except (OSError,ValueError,TypeError):
        return None


def duration_us_path(path,kind):
    if kind not in ('audio','video') or not shutil.which('ffprobe'):
        return None
    try:
        # Do not permit network protocols or playlists, only known containers.
        result=subprocess.run(['ffprobe','-v','error','-protocol_whitelist','file,pipe',
            '-format_whitelist','mov,matroska,webm,mp3,wav,ogg,aac,flac',
            '-show_entries','format=duration:stream=codec_type','-of','json','-i',str(path)],
            capture_output=True,timeout=8,check=True)
        if len(result.stdout)>256*1024:return None
        value=json.loads(result.stdout)
        if kind not in {s.get('codec_type') for s in value.get('streams',[])}:return None
        seconds=Decimal(value['format']['duration'])
        micros=seconds*1_000_000
        if not micros.is_finite() or micros!=micros.to_integral_value() or not 0<micros<=120*60*1_000_000:return None
        return int(micros)
    except (OSError,ValueError,TypeError,KeyError,InvalidOperation,subprocess.SubprocessError):
        return None
