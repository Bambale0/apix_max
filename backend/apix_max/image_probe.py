"""Bounded decoder validation of original provider image bytes; no transcoding."""
import json
import shutil
import subprocess

# The same decoder resource ceiling as the upstream image handling. This is
# a safety bound, not a model resolution or delivery policy.
SAFE_PIXELS=89_478_485
FORMATS='bmp_pipe,gif,gif_pipe,jpeg_pipe,png_pipe,webp_pipe'
MIMES={'image/png','image/jpeg','image/webp','image/gif','image/bmp'}


def probe_dimensions(path,mime):
    if mime not in MIMES or not shutil.which('ffprobe'):return None
    try:
        result=subprocess.run(['ffprobe','-v','error','-max_alloc','536870912','-protocol_whitelist','file,pipe',
            '-format_whitelist',FORMATS,'-show_entries','stream=codec_type,width,height','-of','json','-i',str(path)],
            capture_output=True,timeout=10,check=True)
        if len(result.stdout)>256*1024:return None
        rows=[x for x in json.loads(result.stdout)['streams'] if x.get('codec_type')=='video']
        if len(rows)!=1:return None
        w,h=rows[0]['width'],rows[0]['height']
        if type(w) is not int or type(h) is not int or min(w,h)<1 or w*h>SAFE_PIXELS:return None
        return w,h
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):return None


def verify_image(path,mime):
    dimensions=probe_dimensions(path,mime)
    if not dimensions or not shutil.which('ffmpeg'):return None
    try:
        # Decode one image frame into null; output is not re-encoded or stored.
        # Bounded codec allocation, pixels, protocols and wall clock.
        subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-max_alloc','536870912',
            '-protocol_whitelist','file,pipe','-format_whitelist',FORMATS,'-threads','1',
            '-max_pixels',str(SAFE_PIXELS),'-i',str(path),'-map','0:v:0','-frames:v','1','-f','null','-'],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=25,check=True)
        return dimensions
    except (OSError,ValueError,subprocess.SubprocessError):return None
