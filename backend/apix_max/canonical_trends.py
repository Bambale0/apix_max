"""Public signed, read-only canonical trends catalog; no recipe or admission."""
import os
from .canonical_client import CanonicalError
from .canonical_feed import ident,CURSOR,nonnegative,timestamp

def enabled(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_TRENDS_READ_ENABLED")=="1"

def string(value,maximum,minimum=0):
    return isinstance(value,str) and minimum<=len(value)<=maximum

class TrendReader:
    def __init__(self,client):self.client=client

    def _card(self,actor,row,expected=None):
        if not isinstance(row,dict):raise CanonicalError()
        try:prompt_id=ident(row.get("id"))
        except CanonicalError:raise CanonicalError() from None
        if (expected is not None and prompt_id!=expected or row.get("kind") not in ("image","video")
            or not string(row.get("category"),32,1) or not string(row.get("category_title"),80,1)
            or not string(row.get("title"),60) or not string(row.get("description"),200)
            or not timestamp(row.get("created_at")) or not nonnegative(row.get("likes")) or not nonnegative(row.get("uses_count"))
            or row.get("can_run") is not False):raise CanonicalError()
        preview=row.get("preview")
        if preview is not None:
            if not isinstance(preview,dict) or preview.get("type") not in ("image","video") or preview.get("path")!=f"/internal/v1/trends/{prompt_id}/preview":raise CanonicalError()
            preview={"type":preview["type"],"handle":self.client.media_handle(actor,preview["path"],preview["type"],trend=True)}
        return {**{k:row[k] for k in ("id","kind","category","category_title","title","description","created_at","likes","uses_count","can_run")},"preview":preview}

    def page(self,actor,limit=20,cursor=None):
        if type(limit) is not int or not 1<=limit<=50 or cursor is not None and (not isinstance(cursor,str) or not CURSOR.fullmatch(cursor)):raise CanonicalError(422)
        query=[("limit",str(limit))]
        if cursor:query.append(("cursor",cursor))
        v=self.client._call(actor,"GET","/trends",query)
        rows=v.get("items");next_cursor=v.get("next_cursor")
        if not isinstance(rows,list) or len(rows)>limit or next_cursor is not None and (not isinstance(next_cursor,str) or not CURSOR.fullmatch(next_cursor)):raise CanonicalError()
        items=[self._card(actor,row) for row in rows]
        if len(set(i["id"] for i in items))!=len(items):raise CanonicalError()
        return {"items":items,"next_cursor":next_cursor}

    def detail(self,actor,prompt_id):
        prompt_id=ident(prompt_id)
        return self._card(actor,self.client._call(actor,"GET",f"/trends/{prompt_id}"),prompt_id)
