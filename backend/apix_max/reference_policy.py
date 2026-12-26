"""One typed video-reference contract for quote and transport preflight.

No network access or transformations. Duration is measured on owned bytes.
Repeated references count independently, as do the provider's numbered slots.
"""
from collections import Counter
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

MediaKind = Literal['image','video','audio']
MARKER = re.compile(r'@(Image|Video|Audio) ([1-9][0-9]{0,2})(?![\w])')

class ReferencePolicy(BaseModel):
    model_config=ConfigDict(extra='forbid', frozen=True)
    limits: dict[MediaKind,StrictInt]
    total: int=Field(ge=1,le=50,strict=True)
    max_bytes: int=Field(ge=1,le=96*1024*1024,strict=True)
    max_file_bytes: int|None=Field(default=None,ge=1,le=96*1024*1024,strict=True)
    marker_style: Literal["canonical","grok_zero_based","grok_one_based"]="canonical"
    min_duration_us: dict[MediaKind,StrictInt]=Field(default_factory=dict)
    max_duration_us: dict[MediaKind,StrictInt]=Field(default_factory=dict)
    max_total_duration_us: dict[MediaKind,StrictInt]=Field(default_factory=dict)
    output_plus_video_max_us: int|None=Field(default=None,ge=1,le=120_000_000,strict=True)
    audio_requires_visual: bool=False
    numbered_markers: bool=True

    @model_validator(mode='after')
    def consistent(self):
        if self.max_file_bytes is not None and self.max_file_bytes>self.max_bytes:raise ValueError('Invalid reference byte bounds')
        if self.marker_style in ('grok_zero_based','grok_one_based') and (not self.numbered_markers or set(self.limits)!={'image'}):raise ValueError('Grok uses image-only markers')
        if not self.limits or any(not 1<=n<=self.total for n in self.limits.values()) or self.total>sum(self.limits.values()):raise ValueError('Invalid reference counts')
        for mapping in (self.min_duration_us,self.max_duration_us,self.max_total_duration_us):
            if any(k not in self.limits or k=='image' or not 1<=v<=120_000_000 for k,v in mapping.items()):raise ValueError('Invalid reference duration')
        for kind,n in self.min_duration_us.items():
            if n>self.max_duration_us.get(kind,120_000_000) or n>self.max_total_duration_us.get(kind,120_000_000):raise ValueError('Inverted duration bounds')
        if self.output_plus_video_max_us is not None and 'video' not in self.limits:raise ValueError('Video reference bound without video')
        if self.audio_requires_visual and ('audio' not in self.limits or not {'image','video'}.intersection(self.limits)):raise ValueError('Audio dependency impossible')
        return self

    def check(self,*,mode,prompt,duration,refs):
        """refs: ordered (kind, bytes, measured duration in microseconds)."""
        counts=Counter();elapsed=Counter();size=0
        for kind,n,measured in refs:
            if kind not in self.limits or type(n) is not int or n<=0:raise ValueError('Тип референса не поддерживается')
            if self.max_file_bytes is not None and n>self.max_file_bytes:raise ValueError('Размер одного референса превышает лимит')
            counts[kind]+=1;size+=n
            if counts[kind]>self.limits[kind] or sum(counts.values())>self.total or size>self.max_bytes:raise ValueError('Превышен лимит референсов')
            if kind in ('video','audio'):
                if type(measured) is not int or measured<self.min_duration_us.get(kind,1) or measured>self.max_duration_us.get(kind,120_000_000):raise ValueError('Недопустимая длительность референса')
                elapsed[kind]+=measured
                if elapsed[kind]>self.max_total_duration_us.get(kind,120_000_000):raise ValueError('Превышена общая длительность референсов')
        if (mode=='text' and counts) or (mode!='text' and mode not in counts):raise ValueError('Режим не совпадает с референсами')
        if self.audio_requires_visual and counts['audio'] and not (counts['image'] or counts['video']):raise ValueError('Для аудио нужен фото- или видеореференс')
        if self.output_plus_video_max_us is not None and (type(duration) is not int or duration*1_000_000+elapsed['video']>self.output_plus_video_max_us):raise ValueError('Превышена длительность видео с референсами')
        if self.numbered_markers:
            for marker in MARKER.finditer(prompt):
                if int(marker.group(2))>counts[marker.group(1).lower()]:raise ValueError('Промпт ссылается на отсутствующий референс')
            if '@' in MARKER.sub('',prompt):raise ValueError('Недопустимый ярлык референса')
        self.provider_prompt(prompt)

    def provider_prompt(self,prompt):
        if self.marker_style=='canonical':return prompt
        # Raw transport markers would bypass the one-based owner-slot checks.
        if re.search(r'<\s*(?:IMAGE|VIDEO|AUDIO)\b|<\s*(?:IMAGE|VIDEO|AUDIO)_',prompt,re.I):raise ValueError('Используйте ярлыки @Image N')
        translated=MARKER.sub(lambda m:f'<IMAGE_{int(m.group(2))-1}>' if self.marker_style=='grok_zero_based' else f'@image{int(m.group(2))}',prompt)
        if len(translated)>(4000 if self.marker_style=='grok_zero_based' else 5000):raise ValueError('Промпт слишком длинный после подстановки ярлыков')
        return translated
