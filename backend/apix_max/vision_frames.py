"""Bounded local visual sampling: provider receives selected frames, never source audio."""
from pathlib import Path
import subprocess
import tempfile

def sampled_frames(data:bytes,measured_us:int)->list[tuple[int,bytes]]:
    if type(measured_us) is not int or measured_us<=0 or len(data)>20*1024*1024:
        raise ValueError('Invalid source video')
    # Include first and late frames, up to 8 samples. Avoid seek beyond duration.
    count=min(8,max(1,(measured_us+999999)//1000000))
    times=[i*measured_us//count for i in range(count)]
    with tempfile.TemporaryDirectory(prefix='apix-max-visual-') as name:
        path=Path(name)/'input';path.write_bytes(data);frames=[]
        for ts in times:
            try:
                result=subprocess.run(['ffmpeg','-nostdin','-v','error','-threads','1',
                   '-protocol_whitelist','file,pipe','-format_whitelist','mov,matroska,webm',
                   '-ss',f'{ts/1000000:.6f}','-i',str(path),'-map','0:v:0','-an','-sn','-dn',
                   '-frames:v','1','-vf','scale=640:640:force_original_aspect_ratio=decrease',
                   '-threads','1','-f','image2pipe','-vcodec','mjpeg','pipe:1'],
                   capture_output=True,timeout=5,check=True)
            except (OSError,subprocess.SubprocessError) as exc:raise ValueError('Video sample failed') from exc
            if not result.stdout.startswith(b'\xff\xd8\xff') or not 0<len(result.stdout)<=1024*1024:
                raise ValueError('Invalid video sample')
            frames.append((ts,result.stdout))
    return frames
