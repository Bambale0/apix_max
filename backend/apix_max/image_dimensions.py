"""Bounded header-only dimensions for exact provider-specific photo limits.

No decompression, transformation, network, or generic upload restrictions.
An unsupported or malformed header is not usable as dimension evidence.
"""
def dimensions(data:bytes,mime:str)->tuple[int,int]|None:
    def le(b):return int.from_bytes(b,'little')
    def be(b):return int.from_bytes(b,'big')
    if mime=='image/gif':
        if len(data)<10 or not data.startswith((b'GIF87a',b'GIF89a')):return None
        return le(data[6:8]),le(data[8:10])
    if mime=='image/bmp':
        if len(data)<26 or data[:2]!=b'BM':return None
        dib=le(data[14:18])
        if dib==12:return le(data[18:20]),le(data[20:22])
        if dib>=40:
            w=int.from_bytes(data[18:22],'little',signed=True);h=int.from_bytes(data[22:26],'little',signed=True)
            return w,abs(h)
        return None
    if mime=='image/png':
        if len(data)<33 or data[:16]!=b'\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR':return None
        return be(data[16:20]),be(data[20:24])
    if mime=='image/jpeg':
        if data[:2]!=b'\xff\xd8':return None
        pos=2
        # Scan bounded metadata before SOS, never entropy-coded pixels.
        while pos+4<=min(len(data),1024*1024):
            if data[pos]!=255:return None
            while pos<len(data) and data[pos]==255:pos+=1
            if pos+3>len(data):return None
            marker=data[pos];pos+=1
            if marker in (0,0xd8,0xd9,0xda):return None
            length=be(data[pos:pos+2])
            if length<2 or pos+length>len(data):return None
            if marker in (0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf):
                if length<8:return None
                return be(data[pos+5:pos+7]),be(data[pos+3:pos+5])
            pos+=length
        return None
    if mime=='image/webp':
        if len(data)<30 or data[:4]!=b'RIFF' or data[8:12]!=b'WEBP' or le(data[4:8])+8!=len(data):return None
        kind=data[12:16];size=le(data[16:20])
        if size+20>len(data):return None
        if kind==b'VP8X' and size==10:return 1+le(data[24:27]),1+le(data[27:30])
        if kind==b'VP8L' and size>=5 and data[20]==0x2f:
            bits=le(data[21:25]);return 1+(bits&0x3fff),1+((bits>>14)&0x3fff)
        if kind==b'VP8 ' and size>=10 and data[23:26]==b'\x9d\x01\x2a':
            return le(data[26:28])&0x3fff,le(data[28:30])&0x3fff
    return None

def minimum_dimensions(data,mime,minimum,max_aspect_milli=None):
    size=dimensions(data,mime)
    return bool(size and all(minimum<=n<=65535 for n in size) and (max_aspect_milli is None or max(size)*1000<=min(size)*max_aspect_milli))
