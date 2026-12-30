"""Preserve MAX long-paste chunks exactly, matching APIX Telegram.
Ordinary independently written messages remain newline-separated.
"""
MAX_PASTE_THRESHOLD = 3900
OVERFLOW = 'Лимит промпта превышен. Ничего не отправлено. Очистите или замените промпт целиком.'

def compose(d, event):
    raw = event.raw_text if event.raw_text is not None else event.value
    replace = d.get('replace_prompt') and bool(raw.strip())
    previous = '' if replace else d.get('prompt', '')
    # MAX's 4000-character transport limit is not the model limit.
    long = d.get('long_prompt', False) or (d['max_prompt'] > 4000 and len(raw.encode('utf-16-le')) // 2 >= MAX_PASTE_THRESHOLD)
    if d.get('prompt_overflow') and not replace:
        return {**d, 'quote':None}, OVERFLOW, False
    if not raw and event.name == 'attachment':
        return d, '', True
    content = raw if long else raw.strip()
    prompt = previous + content if long else '\n'.join(filter(None,[previous,content]))
    if len(prompt)>d['max_prompt']:
        return {**d,'prompt_overflow':True,'quote':None}, OVERFLOW, False
    if not prompt.strip() and event.name!='attachment':
        return d,'Введите непустой промпт.',False
    return {**d,'prompt':prompt,'long_prompt':bool(long),'prompt_overflow':False,'replace_prompt':False,'quote':None},'',True
