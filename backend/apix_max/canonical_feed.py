"""Owner-pilot, canonical desired-state feed interactions and private work views."""
import os
import re
from datetime import datetime
from .canonical_client import CanonicalError,DECIMAL

WORK_ID=re.compile(r"[1-9][0-9]{0,18}")
CURSOR=re.compile(r"[A-Za-z0-9_.=-]{1,2048}")
def ident(value):
    if not isinstance(value,str) or not WORK_ID.fullmatch(value) or int(value)>=2**63:
        raise CanonicalError(404)
    return value

def flags(owner,env=os.environ):
    # Missing owner is never implicit permission; existing read-only contour stays read-only.
    return (owner is not None and env.get("APIX_MAX_CANONICAL_FEED_WRITE_ENABLED")=="1",
            owner is not None and env.get("APIX_MAX_CANONICAL_WORKS_READ_ENABLED")=="1")

def nonnegative(value):
    return type(value) is int and 0<=value<2**63

def timestamp(value):
    if not isinstance(value,str) or len(value)>80:return False
    try:return datetime.fromisoformat(value.replace("Z","+00:00")).tzinfo is not None
    except ValueError:return False

class FeedInteractions:
    def __init__(self,client,write,works):
        self.client=client
        self.write_enabled=write
        self.works_enabled=works

    def linked(self,actor,enabled):
        if not enabled:raise CanonicalError(404)
        if self.client.me(actor).get("linked") is not True:raise CanonicalError(403)

    def like(self,actor,work_id,liked=None):
        self.linked(actor,self.write_enabled)
        work_id=ident(work_id)
        if liked is not None and type(liked) is not bool:raise CanonicalError(422)
        v=self.client._call(actor,"GET" if liked is None else "PUT",f"/feed/{work_id}/like",payload=None if liked is None else {"liked":liked})
        if type(v.get("id")) is not int or v["id"]!=int(work_id) or type(v.get("liked")) is not bool or not nonnegative(v.get("likes_count")) or liked is not None and v["liked"] is not liked:
            raise CanonicalError()
        return {"id":work_id,"liked":v["liked"],"likes_count":v["likes_count"]}

    def publication(self,actor,work_id,published=None,revision=None):
        self.linked(actor,self.write_enabled and self.works_enabled)
        work_id=ident(work_id)
        path=f"/feed/{work_id}/publication"
        def checked(value):
            if type(value.get("id")) is not int or value["id"]!=int(work_id) or type(value.get("published")) is not bool or not nonnegative(value.get("revision")):raise CanonicalError()
            return {"id":work_id,"published":value["published"],"revision":value["revision"]}
        # Central GET is actor-scoped ownership proof. Do not infer identity from MAX local job IDs.
        current=checked(self.client._call(actor,"GET",path))
        if published is None:return current
        if type(published) is not bool or not nonnegative(revision):raise CanonicalError(422)
        if current["revision"]!=revision:raise CanonicalError(409)
        v=checked(self.client._call(actor,"PUT",path,payload={"published":published,"expected_revision":revision}))
        if v["published"] is not published or v["revision"]<revision:raise CanonicalError()
        return v

    def works(self,actor,limit=20,cursor=None):
        self.linked(actor,self.works_enabled)
        if type(limit) is not int or not 1<=limit<=50 or cursor is not None and (not isinstance(cursor,str) or not CURSOR.fullmatch(cursor)):raise CanonicalError(422)
        query=[("limit",str(limit))]
        if cursor:query.append(("cursor",cursor))
        v=self.client._call(actor,"GET","/works",query)
        rows=v.get("items");next_cursor=v.get("next_cursor")
        if not isinstance(rows,list) or len(rows)>limit or next_cursor is not None and (not isinstance(next_cursor,str) or not CURSOR.fullmatch(next_cursor)):raise CanonicalError()
        output=[];seen=set()
        for row in rows:
            if not isinstance(row,dict):raise CanonicalError()
            try:work_id=ident(row.get("work_id"))
            except CanonicalError:raise CanonicalError() from None
            if (work_id in seen or row.get("kind") not in ("image","video","music")
                or not isinstance(row.get("model"),str) or not 1<=len(row["model"])<=128
                or row.get("status") not in ("pending","processing","done","failed")
                or not timestamp(row.get("created_at")) or row.get("finished_at") is not None and not timestamp(row["finished_at"])
                or not isinstance(row.get("credits"),str) or not DECIMAL.fullmatch(row["credits"])
                or type(row.get("is_public")) is not bool or type(row.get("can_publish")) is not bool
                or not nonnegative(row.get("publication_revision"))):raise CanonicalError()
            seen.add(work_id)
            media=row.get("media")
            if not isinstance(media,list) or len(media)>6 or media and row["status"]!="done":raise CanonicalError()
            files=[];paths=set()
            for item in media:
                if not isinstance(item,dict) or item.get("type") not in ("image","video"):raise CanonicalError()
                path=item.get("path")
                if not isinstance(path,str) or not re.fullmatch(r"/internal/v1/works/"+work_id+r"/media/[0-5]",path) or path in paths:raise CanonicalError()
                paths.add(path);files.append({"handle":self.client.media_handle(actor,path,item["type"],private=True),"type":item["type"]})
            if row["can_publish"] and (row["status"]!="done" or not files):raise CanonicalError()
            output.append({**{k:row[k] for k in ("work_id","kind","model","status","created_at","finished_at","credits","is_public","can_publish","publication_revision")},"media":files})
        return {"items":output,"next_cursor":next_cursor}
