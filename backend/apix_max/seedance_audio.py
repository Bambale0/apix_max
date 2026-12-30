"""Reviewed Seedance 2.5 photo/audio-only model contract.

TG source api/seedance25_audio.py: MP3/WAV, 15 MB, 2–30 seconds
per clip and 30 seconds combined. This is not a global media restriction.
"""
VERSION='sdk-d27b658-seedance-audio-v3:seedance-2.5'
MODEL_KEY='bytedance/seedance-2-5'
AUDIO_MAX_BYTES=15_000_000
AUDIO_MIMES=('audio/mpeg','audio/wav')

def verify_audio(mime,size,prefix):
    if mime not in AUDIO_MIMES or type(size) is not int or not 0<size<=AUDIO_MAX_BYTES:
        raise ValueError('Seedance 2.5: аудио MP3 или WAV до 15 МБ')
    if not isinstance(prefix,bytes):raise ValueError('Не удалось проверить аудио Seedance 2.5')
    if mime=='audio/wav':
        valid=prefix.startswith(b'RIFF') and prefix[8:12]==b'WAVE'
    else:
        valid=prefix.startswith(b'ID3') or len(prefix)>1 and prefix[0]==255 and prefix[1]&224==224
    if not valid:raise ValueError('Не удалось проверить аудио Seedance 2.5')
