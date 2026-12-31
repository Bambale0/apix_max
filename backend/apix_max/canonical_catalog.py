"""Finite, reviewed canonical catalog intersection. No generic admission."""
from dataclasses import dataclass
import hashlib
import json
import os
import re
from .canonical_client import CanonicalClient,CanonicalError
from .model_policy import NeironychOnly
from .image_candidates import reviewed_image_candidates
from .model_registry import load_candidates
from .model_policy import public_model_ids
from .omni_candidates import happywan_candidate,advanced_candidates

KEY=re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
MODEL_ID=re.compile(r"[a-z0-9][a-z0-9.-]{0,127}")
REVISION=re.compile(r"[a-f0-9]{64}")
MAX_ITEMS=64
MAX_VARIANTS=256

class CatalogError(CanonicalError):
    def __init__(self,status=503):super().__init__(status)

def canonical_json(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")

@dataclass(frozen=True)
class TextSettings:
    quality:str
    aspect_ratio:str
    count:int
    resolution:str|None=None
    @classmethod
    def parse(cls,value):
        if not isinstance(value,dict) or set(value) not in ({"quality","aspect_ratio","count"},{"quality","aspect_ratio","count","resolution"}):raise CatalogError()
        if (not isinstance(value["quality"],str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,24}",value["quality"])
            or not isinstance(value["aspect_ratio"],str) or not re.fullmatch(r"[1-9][0-9]{0,2}:[1-9][0-9]{0,2}",value["aspect_ratio"])
            or type(value["count"]) is not int or not 1<=value["count"]<=6):raise CatalogError()
        resolution=value.get("resolution")
        if "resolution" in value and (not isinstance(resolution,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,24}",resolution)):raise CatalogError()
        return cls(value["quality"],value["aspect_ratio"],value["count"],resolution)
    def wire(self):
        return {"quality":self.quality,"aspect_ratio":self.aspect_ratio,"count":self.count,**({"resolution":self.resolution} if self.resolution is not None else {})}

@dataclass(frozen=True)
class VideoSettings:
    resolution:str
    duration:int
    aspect_ratio:str
    generate_audio:bool
    count:int
    @classmethod
    def parse(cls,value):
        if not isinstance(value,dict) or set(value)!={"resolution","duration","aspect_ratio","generate_audio","count"}:raise CatalogError()
        if (not isinstance(value["resolution"],str) or not re.fullmatch(r"[1-9][0-9]{2,3}p",value["resolution"])
            or type(value["duration"]) is not int or not 1<=value["duration"]<=60
            or not isinstance(value["aspect_ratio"],str) or not re.fullmatch(r"[1-9][0-9]{0,2}:[1-9][0-9]{0,2}",value["aspect_ratio"])
            or type(value["generate_audio"]) is not bool or type(value["count"]) is not int or not 1<=value["count"]<=6):raise CatalogError()
        return cls(**value)
    def wire(self):return {"resolution":self.resolution,"duration":self.duration,"aspect_ratio":self.aspect_ratio,"generate_audio":self.generate_audio,"count":self.count}

@dataclass(frozen=True)
class ServerVariant:
    settings:TextSettings|VideoSettings
    max_prompt_bytes:int
    max_prompt_chars:int|None

@dataclass(frozen=True)
class ServerModel:
    model_key:str
    provider_model:str
    contract_revision:str
    variants:tuple[ServerVariant,...]
    kind:str

@dataclass(frozen=True)
class ServerCatalog:
    revision:str
    items:tuple[ServerModel,...]
    @classmethod
    def parse(cls,value):
        if not isinstance(value,dict) or set(value)!={"revision","items"} or not isinstance(value["revision"],str) or not REVISION.fullmatch(value["revision"]):raise CatalogError()
        rows=value["items"]
        if not isinstance(rows,list) or len(rows)>MAX_ITEMS:raise CatalogError()
        # The registry digest covers the exact emitted list (including order).
        if hashlib.sha256(canonical_json(rows)).hexdigest()!=value["revision"]:raise CatalogError()
        output=[];seen=set()
        for row in rows:
            if (not isinstance(row,dict) or set(row)!={"model_key","provider_model","kind","contract_revision","variants"}
                or row["kind"] not in ("image","video") or not isinstance(row["model_key"],str) or not KEY.fullmatch(row["model_key"])
                or not isinstance(row["provider_model"],str) or not MODEL_ID.fullmatch(row["provider_model"])
                or not isinstance(row["contract_revision"],str) or not KEY.fullmatch(row["contract_revision"])
                or row["model_key"] in seen or not isinstance(row["variants"],list) or not 1<=len(row["variants"])<=MAX_VARIANTS):raise CatalogError()
            seen.add(row["model_key"]);variants=[];settings_seen=set()
            for variant in row["variants"]:
                if (not isinstance(variant,dict) or set(variant)!={"mode","settings","max_prompt_bytes","max_prompt_chars"}
                    or variant["mode"]!="text" or type(variant["max_prompt_bytes"]) is not int or not 1<=variant["max_prompt_bytes"]<=65536
                    or variant["max_prompt_chars"] is not None and (type(variant["max_prompt_chars"]) is not int or not 1<=variant["max_prompt_chars"]<=20000)):raise CatalogError()
                settings=(TextSettings if row["kind"]=="image" else VideoSettings).parse(variant["settings"])
                if settings in settings_seen:raise CatalogError()
                settings_seen.add(settings);variants.append(ServerVariant(settings,variant["max_prompt_bytes"],variant["max_prompt_chars"]))
            output.append(ServerModel(row["model_key"],row["provider_model"],row["contract_revision"],tuple(variants),row["kind"]))
        return cls(value["revision"],tuple(output))

@dataclass(frozen=True)
class LocalVariant:
    canonical_model:str
    provider_model:str
    contract_revision:str
    local_key:str
    local_route_version:str
    settings:TextSettings
    max_prompt_chars:int
    canonical_only:bool=False
    kind:str="image"

# Deliberately finite compatibility review. Do not construct combinations
# from independent quality/ratio/count arrays, or activate just because a
# model is present in the upstream public snapshot. The matched-v1 route
# has no explicit aspect ratio option; only explicit image-edit-v2 text
# route is compatible with this canonical finite text variant.
REVIEWED=(LocalVariant("nano-banana-2","nano-banana-2","canonical-nb2-text-1k-1to1-v1",
    "nano-banana-2","sdk-d27b658-image-edit-v2:nano-banana-2",TextSettings("1K","1:1",1),4000),)

EXPANDED=(
    LocalVariant("nano-banana-2.1","nano-banana-2.1","canonical-nb21-text-1k-1to1-v1","nano-banana-2.1","sdk-d27b658-image-edit-v2:nano-banana-2.1",TextSettings("1K","1:1",1),4000),
    LocalVariant("nano-banana-pro","nano-banana-pro","canonical-nbpro-text-1k-1to1-v1","nano-banana-pro","sdk-d27b658-image-edit-v2:nano-banana-pro",TextSettings("1K","1:1",1),4000),
    # Central TG #469 b37c567d uses core.neironych_nano3_contract.build_payload
    # and tests exact aspect_ratio/resolution/n, provider response recovery.
    # This marker is NOT a local legacy Route or an enabled dispatch contract.
    LocalVariant("nano-banana-3","nano-banana-3","canonical-nb3-text-1k-1to1-v1","nano-banana-3","canonical-only:tg-b37c567d:nano-banana-3",TextSettings("1K","1:1",1),4000,True),
)

# Canonical-only HappyWan finite direct TG #471 contract. A local
# existing reviewed HappyWan transport verifies exact model and supported
# settings; no local dispatch route is selected by this mapping.
VIDEO_REVIEWED=(LocalVariant("happywan","happywan","canonical-happywan-text-480p-4s-9to16-silent-v1",
    "happywan","canonical-only:tg-34b1a4f4:happywan",VideoSettings("480p",4,"9:16",False,1),20000,True,"video"),)

SEEDANCE_REVIEWED=(LocalVariant("bytedance/seedance-2-5","seedance-2.5","canonical-seedance25-text-480p-4s-9to16-silent-v1",
    "bytedance/seedance-2-5","canonical-only:tg-d0864cb1:seedance-2.5",VideoSettings("480p",4,"9:16",False,1),40000,True,"video"),)

# Canonical-only text compatibility, with distinct source/provider identity.
# Muse exact TG #478 and Seedream exact TG #479, legacy routes unchanged.
EXTRA_PHOTO_REVIEWED=(
    LocalVariant("muse-image-2","muse-image-2","canonical-muse2-text-1k-1to1-v1","muse-image-2","canonical-only:tg-5e498ad4:muse-image-2",TextSettings("1K","1:1",1),4000,True),
    LocalVariant("seedream/5-pro-text-to-image","seedream-5.0-pro","canonical-seedream5-text-basic-1to1-v1","seedream/5-pro-text-to-image","canonical-only:tg-eea2ff77:seedream5-text",TextSettings("basic","1:1",1),5000,True),
)

# Exact TG #482 direct 2K/2048x2048 medium wire and charge-proof
# contracts. Legacy GPT2 1K and Sunburst 4K routes deliberately do not
# support this variant; a canonical-only marker cannot select them.
GPT_PHOTO_REVIEWED=(
    LocalVariant("gpt-image-2-text-to-image","gpt-image-2","canonical-gpt2-text-2k-1to1-v1","gpt-image-2-text-to-image","canonical-only:tg-7d5a02cb:gpt2-text",TextSettings("2K","1:1",1),4000,True),
    LocalVariant("gpt-image-2.5-sunburst","gpt-image-2.5-sunburst","canonical-gpt25-sunburst-text-2k-1to1-v1","gpt-image-2.5-sunburst","canonical-only:tg-7d5a02cb:gpt25-sunburst",TextSettings("2K","1:1",1),4000,True),
)

def gpt_photos_enabled(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_GPT_PHOTO_PILOT_ENABLED")=="1"

def extra_photos_enabled(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_EXTRA_PHOTO_PILOT_ENABLED")=="1"

def seedance_enabled(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_SEEDANCE25_PILOT_ENABLED")=="1"

def video_enabled(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_VIDEO_PILOT_ENABLED")=="1"

def expanded(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_PHOTO_EXPANSION_ENABLED")=="1"

def locally_verified(local):
    if local.kind=="video":
        if local.provider_model not in public_model_ids():return False
        if local==VIDEO_REVIEWED[0]:spec,route=happywan_candidate(expanded=True,edit=True)
        elif local==SEEDANCE_REVIEWED[0]:
            # Exact TG #474 direct Seedance payload accepts 40000 UTF8
            # bytes. Existing legacy MAX 4000-char local generation route
            # remains unchanged; canonical-only marker never dispatches it.
            _,spec,route=advanced_candidates()[local.local_key]
        else:return False
        verified=NeironychOnly().routes.get((local.local_key,route.version));settings=local.settings
        return (verified==route and route.kind=="video" and route.upstream_model==local.provider_model
            and "text" in route.allowed_modes and route.generate_audio_option and route.require_billed_duration
            and settings.duration in route.video_durations and settings.resolution in route.video_resolutions
            and settings.aspect_ratio in route.video_ratios and settings.count==1 and settings.generate_audio is False
            and "text" in spec.modes and settings.count in spec.counts and (local==SEEDANCE_REVIEWED[0] or local.max_prompt_chars<=spec.max_prompt)
            and (local.local_key,local.local_route_version) not in NeironychOnly().routes)
    if local in GPT_PHOTO_REVIEWED:
        if local.provider_model not in public_model_ids():return False
        row=next((x for x in load_candidates() if x["key"]==local.local_key),None)
        if row is None:return False
        spec=row["generation"];legacy=NeironychOnly().routes.get((local.local_key,row["version"]))
        expected_matrix={"1K":{"1:1":"1024x1024"}} if local==GPT_PHOTO_REVIEWED[0] else {"4K":{"16:9":"3840x2160"}}
        return (row["upstream_model"]==local.provider_model and row["kind"]=="image" and row["endpoint"]=="image"
            and spec["verified"] is True and spec["modes"]==["text"] and spec["counts"]==[1] and spec["max_prompt"]>=local.max_prompt_chars
            and legacy is not None and legacy.upstream_model==local.provider_model and tuple(legacy.allowed_modes)==("text",)
            and legacy.image_size_matrix==expected_matrix and "2K" not in legacy.image_size_matrix
            and (local.local_key,local.local_route_version) not in NeironychOnly().routes)
    if local.canonical_only:
        if local not in (EXPANDED[-1],*EXTRA_PHOTO_REVIEWED) or local.provider_model not in public_model_ids():return False
        row=next((x for x in load_candidates() if x["key"]==local.local_key),None)
        if row is None:return False
        spec=row["generation"];seedream=local==EXTRA_PHOTO_REVIEWED[1]
        # Seedream source tariff 'basic' is explicitly the local display
        # quality 1K, not a second provider model or alias. Its longer
        # canonical-only prompt bound is evidenced by TG #479, never
        # advertised for the unchanged local route.
        quality="1K" if seedream else local.settings.quality
        identity=(row["upstream_model"]==local.provider_model and row["kind"]=="image"
            and row["endpoint"]=="image" and spec["verified"] is True and "text" in spec["modes"]
            and quality in spec["quality"] and local.settings.aspect_ratio in spec["aspect_ratio"]
            and local.settings.count in spec["counts"] and (seedream or local.max_prompt_chars<=spec["max_prompt"])
            and (local.local_key,local.local_route_version) not in NeironychOnly().routes)
        if not identity:return False
        if local in EXTRA_PHOTO_REVIEWED:
            legacy=NeironychOnly().routes.get((local.local_key,row["version"]))
            if legacy is None or legacy.upstream_model!=local.provider_model or not legacy.quality_as_resolution or not {"quality","aspect_ratio"}.issubset(legacy.allowed_options):return False
            if seedream:return row["evidence"]["1K"]["source_key"]==local.local_key+"__quality=basic" and local.settings.quality=="basic" and tuple(legacy.allowed_modes)==("text",)
        return True

    route=NeironychOnly().routes.get((local.local_key,local.local_route_version))
    candidate=reviewed_image_candidates().get(local.local_key)
    if route is None or candidate is None:return False
    _,spec,verified_route=candidate
    settings=local.settings
    # Explicit reviewed route and positive shape, not similarity to a
    # provider alias or the union of independently available options.
    return (route==verified_route and route.upstream_model==local.provider_model and route.kind=="image"
        and route.endpoint=="image" and "text" in route.allowed_modes and route.quality_as_resolution
        and settings.resolution is None and settings.aspect_ratio in route.image_ratios
        and settings.quality.lower() in route.image_resolutions and settings.count==route.image_max_outputs==1
        and spec.verified is True and "text" in spec.modes and settings.quality in spec.quality
        and settings.aspect_ratio in spec.aspect_ratio and settings.count in spec.counts
        and 1<=local.max_prompt_chars<=spec.max_prompt)

@dataclass(frozen=True)
class ApprovedVariant:
    local:LocalVariant
    max_prompt_bytes:int
    max_prompt_chars:int
    @property
    def id(self):
        return hashlib.sha256(canonical_json({"model":self.local.canonical_model,"contract_revision":self.local.contract_revision,
            "settings":self.local.settings.wire()})).hexdigest()
    def public(self):
        return {"variant_id":self.id,"mode":"text","settings":self.local.settings.wire(),
            "max_prompt_bytes":self.max_prompt_bytes,"max_prompt_chars":self.max_prompt_chars}

@dataclass(frozen=True)
class CatalogSnapshot:
    revision:str
    variants:tuple[ApprovedVariant,...]
    def public(self):
        rows={}
        for variant in self.variants:
            local=variant.local
            row=rows.setdefault(local.canonical_model,{"model_key":local.canonical_model,"kind":local.kind,"contract_revision":local.contract_revision,"variants":[]})
            row["variants"].append(variant.public())
        return {"revision":self.revision,"items":list(rows.values())}
    def prepare(self,model_key,variant_id,catalog_revision,prompt):
        if catalog_revision!=self.revision:raise CatalogError(409)
        chosen=next((v for v in self.variants if v.local.canonical_model==model_key and v.id==variant_id),None)
        if chosen is None:raise CatalogError(404)
        if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>chosen.max_prompt_chars:raise CatalogError(422)
        try:
            if len(prompt.encode("utf-8"))>chosen.max_prompt_bytes:raise CatalogError(413)
            data={"model":model_key,"prompt":prompt,**chosen.local.settings.wire()}
            if len(canonical_json(data))>65536:raise CatalogError(413)
        except UnicodeError:raise CatalogError(422) from None
        return PreparedPhoto(self.revision,chosen.local.contract_revision,chosen.local.local_route_version,chosen.id,prompt,chosen.local.settings,model_key)

@dataclass(frozen=True,repr=False)
class PreparedPhoto:
    catalog_revision:str
    contract_revision:str
    local_route_version:str
    variant_id:str
    prompt:str
    settings:TextSettings
    model_key:str
    def exact_quote_body(self):
        """Pure transport preparation only; future adapters own admission."""
        return {"model":self.model_key,"prompt":self.prompt,**self.settings.wire()}

def intersect(value,reviewed=REVIEWED):
    server=ServerCatalog.parse(value);approved=[]
    locals_=[local for local in reviewed if locally_verified(local)]
    for row in server.items:
        for remote in row.variants:
            local=next((v for v in locals_ if v.canonical_model==row.model_key and v.provider_model==row.provider_model
                and v.contract_revision==row.contract_revision and v.kind==row.kind and v.settings==remote.settings),None)
            if local:
                local_byte_cap=40000 if local==SEEDANCE_REVIEWED[0] else 60000 if local.kind=="video" else 20000 if local==EXTRA_PHOTO_REVIEWED[1] else 16000
                approved.append(ApprovedVariant(local,min(local_byte_cap,remote.max_prompt_bytes),min(local.max_prompt_chars,remote.max_prompt_chars or local.max_prompt_chars)))
    return CatalogSnapshot(server.revision,tuple(approved))

def enabled(env=os.environ):
    return env.get("APIX_MAX_CANONICAL_CATALOG_ENABLED")=="1"

class CanonicalCatalogClient:
    """Server-only signed GET and pure verified intersection. Default closed."""
    def __init__(self,client:CanonicalClient,owner_max_id:int,*,allow=False,expand=False,video=False,seedance=False,extra_photos=False,gpt_photos=False):
        if type(owner_max_id) is not int or not 1<=owner_max_id<2**63:raise ValueError("Explicit catalog owner required")
        self.client=client;self.owner=owner_max_id;self.allow=allow;self.expand=expand;self.video=video;self.seedance=seedance;self.extra_photos=extra_photos;self.gpt_photos=gpt_photos
    @property
    def any_video(self):return self.video or self.seedance
    @property
    def any_photo_expansion(self):return self.expand or self.extra_photos or self.gpt_photos
    @property
    def any_long(self):return self.any_video or self.extra_photos
    @classmethod
    def from_env(cls,client,env):
        owner=env.get("APIX_MAX_CANONICAL_NB2_OWNER_MAX_ID","")
        if not re.fullmatch(r"[1-9][0-9]{0,18}",owner):raise ValueError("Explicit catalog owner required")
        if env.get("APIX_MAX_CANONICAL_READ_ENABLED")!="1" or env.get("APIX_MAX_CANONICAL_NB2_PILOT_ENABLED")!="1":raise ValueError("Catalog requires canonical owner pilot")
        return cls(client,int(owner),allow=enabled(env),expand=expanded(env),video=video_enabled(env),seedance=seedance_enabled(env),extra_photos=extra_photos_enabled(env),gpt_photos=gpt_photos_enabled(env))
    def read(self,actor):
        if not self.allow or type(actor) is not int or actor!=self.owner:raise CatalogError(403)
        if self.client.me(actor).get("linked") is not True:raise CatalogError(403)
        return intersect(self.client._call(actor,"GET","/catalog"),REVIEWED+(EXPANDED if self.expand else ())+(VIDEO_REVIEWED if self.video else ())+(SEEDANCE_REVIEWED if self.seedance else ())+(EXTRA_PHOTO_REVIEWED if self.extra_photos else ())+(GPT_PHOTO_REVIEWED if self.gpt_photos else ()))
