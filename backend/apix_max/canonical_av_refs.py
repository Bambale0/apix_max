"""Independent original AV reference transfer pilot, no model admission."""
import os
from sqlalchemy import select
from sqlalchemy.orm import load_only
from .db import MediaObject,CanonicalAVIngress as Ingress,CanonicalAVReferenceTransfer as Transfer
from .canonical_photo_refs import CanonicalPhotoRefs,MAX_SELECTED
from .canonical_photo_media_client import PhotoMediaError
from .canonical_av_media_client import CanonicalAVMediaClient,av_manifest,MIMES,MAX_AV_BYTES
from .media import MediaStore

def kinds_enabled(env=os.environ):
    return frozenset(kind for kind in ("video","audio") if env.get("APIX_MAX_CANONICAL_"+kind.upper()+"_REFS_ENABLED")=="1")

class CanonicalAVRefs(CanonicalPhotoRefs):
    Row=Transfer
    def __init__(self,store,client,owner_max_id,kinds):
        super().__init__(store,client,owner_max_id)
        self.client=CanonicalAVMediaClient(client)
        self.media=MediaStore(store,MAX_AV_BYTES)
        self.kinds=frozenset(kinds)
        if not self.kinds or not self.kinds<=MIMES.keys():raise ValueError("Explicit AV kinds required")
    def _source_limit(self,spec):return MAX_AV_BYTES
    def _scope(self,source=None):return self.Row.kind==source.kind if source is not None else self.Row.kind.in_(self.kinds)
    def _source_query(self,user,account):
        return select(MediaObject).join(Ingress,Ingress.source_id==MediaObject.id).options(load_only(MediaObject.id,MediaObject.user_id,MediaObject.kind,MediaObject.purpose,MediaObject.filename,MediaObject.content_type,MediaObject.size_bytes,MediaObject.sha256,MediaObject.duration_us,MediaObject.created_at)).where(
            MediaObject.user_id==user,MediaObject.purpose=="reference",MediaObject.kind.in_(self.kinds),MediaObject.size_bytes>0,MediaObject.size_bytes<=MAX_AV_BYTES,
            Ingress.user_id==user,Ingress.account_id==account,Ingress.kind==MediaObject.kind,Ingress.sha256==MediaObject.sha256)
    def _source_ok(self,row):return row is not None and row.kind in self.kinds and row.content_type in MIMES[row.kind]
    def _owned(self,s,user,account,ident):
        row=super()._owned(s,user,account,ident)
        if row.kind not in self.kinds:raise PhotoMediaError(404,"not_found")
        return row
    def _row_extra(self,source):return {"kind":source.kind}
    def _make_spec(self,source,key):return av_manifest(key,source.kind,source.content_type,source.size_bytes,source.sha256)
    def _spec(self,row):return av_manifest(row.request_key,row.kind,row.mime,row.size_bytes,row.sha256)
    @staticmethod
    def _meta(row):
        if row.state!="complete" or not row.media_id:raise PhotoMediaError(404,"not_found")
        return {"media_id":row.media_id,"kind":row.kind,"mime":row.media_mime,"size_bytes":row.size_bytes,"sha256":row.sha256,"width":row.width,"height":row.height,"duration_ms":row.duration_ms,"metadata_version":row.metadata_version}
    def _complete_extra(self,user,account,ident,meta):
        with self.store.transaction() as s:
            row=self._owned(s,user,account,ident);source=s.get(Ingress,row.source_id)
            if (not source or source.user_id!=user or source.account_id!=account or source.kind!=meta["kind"] or
                (source.duration_ms,source.width,source.height)!=(meta["duration_ms"],meta["width"],meta["height"])):raise PhotoMediaError(409,"source_changed")
        return {"duration_ms":meta["duration_ms"],"metadata_version":meta["metadata_version"]}
    def view(self,row):return {**super().view(row),"kind":row.kind}
    def selected(self,user,actor):
        account=self._who(user,actor)
        with self.store.transaction() as s:
            rows=s.scalars(select(self.Row).where(self.Row.user_id==user,self.Row.account_id==account,self.Row.selected.is_(True),self._scope()).order_by(self.Row.created_at).limit(MAX_SELECTED*len(self.kinds))).all()
            return [self.view(row) for row in rows]
    def sources(self,user,actor,limit=30):
        account=self._who(user,actor)
        with self.store.transaction() as s:
            rows=s.scalars(self._source_query(user,account).order_by(MediaObject.created_at.desc(),MediaObject.id).limit(limit)).all()
            return [{"id":row.id,"filename":row.filename,"mime":row.content_type,"size_bytes":row.size_bytes,"kind":row.kind} for row in rows if self._source_ok(row)]
    def resolve_edit(self,*args):raise PhotoMediaError(404,"not_found")
    def matches_edit_in(self,*args):return False
