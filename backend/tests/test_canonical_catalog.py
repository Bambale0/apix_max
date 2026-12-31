import hashlib
import hmac
from dataclasses import replace
import httpx
import pytest
from apix_max.canonical_catalog import (
    CanonicalCatalogClient,CatalogError,REVIEWED,canonical_json,intersect,locally_verified,
)
from apix_max.canonical_client import CanonicalClient,Config

ORIGIN="https://canonical.example.test"
KEY=b"offline-test-catalog-key-32-bytes-minimum"
ACCOUNT="49cddbc0-cb17-4de6-b3ac-bd6acac31000"

def model():
    return {"model_key":"nano-banana-2","provider_model":"nano-banana-2","kind":"image",
        "contract_revision":"canonical-nb2-text-1k-1to1-v1","variants":[{"mode":"text",
        "settings":{"quality":"1K","aspect_ratio":"1:1","count":1},"max_prompt_bytes":16000,"max_prompt_chars":None}]}

def registry(items=None):
    rows=[model()] if items is None else items
    return {"revision":hashlib.sha256(canonical_json(rows)).hexdigest(),"items":rows}

def test_exact_finite_intersection_and_no_provider_leak():
    actual=registry()
    snapshot=intersect(actual)
    assert len(snapshot.variants)==1
    assert locally_verified(REVIEWED[0])
    assert not locally_verified(replace(REVIEWED[0],local_route_version="sdk-d27b658-matched-v1:nano-banana-2"))
    public=snapshot.public()
    assert public["revision"]==actual["revision"]
    row=public["items"][0];v=row["variants"][0]
    assert set(row)=={"model_key","kind","contract_revision","variants"}
    assert "provider_model" not in repr(public) and "sdk-d27b658" not in repr(public)
    assert v["settings"]=={"quality":"1K","aspect_ratio":"1:1","count":1}
    assert v["max_prompt_bytes"]==16000 and v["max_prompt_chars"]==4000
    prompt="🍌"*4000
    prepare=snapshot.prepare("nano-banana-2",v["variant_id"],public["revision"],prompt)
    assert prepare.local_route_version=="sdk-d27b658-image-edit-v2:nano-banana-2"
    assert prepare.exact_quote_body()=={"model":"nano-banana-2","prompt":prompt,"quality":"1K","aspect_ratio":"1:1","count":1}
    assert prompt not in repr(prepare)
    with pytest.raises(CatalogError) as err:snapshot.prepare("nano-banana-2",v["variant_id"],public["revision"],prompt+"🍌")
    assert err.value.status==422
    with pytest.raises(CatalogError) as err:snapshot.prepare("nano-banana-2",v["variant_id"],"a"*64,prompt)
    assert err.value.status==409
    with pytest.raises(CatalogError) as err:snapshot.prepare("nano-banana-2","a"*64,public["revision"],prompt)
    assert err.value.status==404

def test_no_cartesian_or_unreviewed_provider_variant_advertisement():
    row=model();extra=row["variants"][0].copy()
    extra["settings"]={"quality":"2K","aspect_ratio":"16:9","count":1}
    row["variants"].append(extra)
    snapshot=intersect(registry([row]))
    assert len(snapshot.variants)==1
    for changes in ({"model_key":"nano-banana-3","provider_model":"nano-banana-3"},
                    {"provider_model":"another-provider"},{"contract_revision":"canonical-nb2-text-v2"}):
        row=model();row.update(changes)
        assert intersect(registry([row])).public()["items"]==[]
    row=model();row["variants"][0]["settings"]["resolution"]="1024"
    assert intersect(registry([row])).public()["items"]==[]
    row=model();row["variants"][0]["max_prompt_bytes"]=3
    narrow=intersect(registry([row]))
    v=narrow.variants[0]
    with pytest.raises(CatalogError) as err:narrow.prepare("nano-banana-2",v.id,narrow.revision,"🍌")
    assert err.value.status==413

@pytest.mark.parametrize("mutate",[
    lambda data:data.update(revision="0"*64),
    lambda data:data["items"][0].update(unknown=True),
    lambda data:data["items"][0]["variants"][0]["settings"].update(count=True),
    lambda data:data["items"][0]["variants"][0].update(mode="edit"),
    lambda data:data["items"][0]["variants"][0].update(max_prompt_bytes=0),
    lambda data:data["items"][0]["variants"][0].update(max_prompt_chars=True),
    lambda data:data["items"][0]["variants"].append(data["items"][0]["variants"][0]),
])
def test_malformed_catalog_never_falls_back(mutate):
    d=registry();mutate(d)
    if d["revision"]!="0"*64:d["revision"]=hashlib.sha256(canonical_json(d["items"])).hexdigest()
    with pytest.raises(CatalogError):intersect(d)

def test_catalog_flag_owner_link_and_actual_signed_get():
    calls=[];state={"linked":False}
    def remote(req):
        calls.append(req.url.path)
        raw="\n".join(("apix-internal-v1",req.method,req.url.raw_path.decode(),"catalog-test",req.headers["x-apix-actor"],req.headers["x-apix-timestamp"],req.headers["x-apix-nonce"],hashlib.sha256(req.content).hexdigest())).encode()
        assert req.headers["x-apix-signature"]==hmac.new(KEY,raw,hashlib.sha256).hexdigest()
        assert req.method=="GET" and not req.content and req.headers.get("x-max-init-data") is None
        if req.url.path=="/internal/v1/me":return httpx.Response(200,json={"linked":True,"account_id":ACCOUNT,"credits":"1.0","referral_balance_rub":"0"} if state["linked"] else {"linked":False})
        if req.url.path=="/internal/v1/catalog":return httpx.Response(200,json=registry())
        raise AssertionError("Unexpected network path")
    with httpx.Client(transport=httpx.MockTransport(remote)) as transport:
        central=CanonicalClient(Config(ORIGIN,"catalog-test",KEY),transport)
        disabled=CanonicalCatalogClient(central,123)
        with pytest.raises(CatalogError):disabled.read(123)
        live=CanonicalCatalogClient(central,123,allow=True)
        with pytest.raises(CatalogError):live.read(124)
        assert calls==[]
        with pytest.raises(CatalogError):live.read(123)
        assert calls==["/internal/v1/me"]
        state["linked"]=True
        assert len(live.read(123).variants)==1
        assert calls==["/internal/v1/me","/internal/v1/me","/internal/v1/catalog"]
        env={"APIX_MAX_CANONICAL_READ_ENABLED":"1","APIX_MAX_CANONICAL_NB2_PILOT_ENABLED":"1","APIX_MAX_CANONICAL_NB2_OWNER_MAX_ID":"123"}
        with pytest.raises(CatalogError):CanonicalCatalogClient.from_env(central,env).read(123)
        with pytest.raises(ValueError):CanonicalCatalogClient.from_env(central,{**env,"APIX_MAX_CANONICAL_READ_ENABLED":"0"})


def expanded_registry():
    from apix_max.canonical_catalog import EXPANDED
    rows=[model()]
    for spec in EXPANDED:
        row=model();row.update(model_key=spec.canonical_model,provider_model=spec.provider_model,contract_revision=spec.contract_revision)
        rows.append(row)
    return registry(rows)

def test_expanded_explicit_only_and_legacy_nb3_route_not_ratio_capable():
    from apix_max.canonical_catalog import EXPANDED
    from apix_max.model_policy import NeironychOnly
    value=expanded_registry()
    assert len(intersect(value).variants)==1
    expanded=intersect(value,REVIEWED+EXPANDED)
    assert len(expanded.variants)==4 and all(locally_verified(v) for v in EXPANDED)
    nb3=EXPANDED[-1]
    assert nb3.canonical_only and (nb3.local_key,nb3.local_route_version) not in NeironychOnly().routes
    assert not locally_verified(replace(nb3,local_route_version="sdk-d27b658-matched-v1:nano-banana-3",canonical_only=False))
    assert "canonical-only" not in repr(expanded.public())
    for item in value["items"]:
        item["variants"][0]["settings"]["aspect_ratio"]="16:9"
    assert not intersect(registry(value["items"]),REVIEWED+EXPANDED).variants


def video_registry():
    from apix_max.canonical_catalog import VIDEO_REVIEWED
    v=VIDEO_REVIEWED[0]
    return registry([model(),{"model_key":v.canonical_model,"provider_model":v.provider_model,"kind":"video","contract_revision":v.contract_revision,
        "variants":[{"mode":"text","settings":v.settings.wire(),"max_prompt_bytes":60000,"max_prompt_chars":20000}]}])

def test_finite_happywan_catalog_only_when_explicit_and_no_photo_regression():
    from apix_max.canonical_catalog import VIDEO_REVIEWED
    from apix_max.model_policy import NeironychOnly
    value=video_registry()
    assert [v.local.canonical_model for v in intersect(value).variants]==["nano-banana-2"]
    snapshot=intersect(value,REVIEWED+VIDEO_REVIEWED)
    assert {v.local.canonical_model for v in snapshot.variants}=={"nano-banana-2","happywan"}
    variant=next(v for v in snapshot.variants if v.local.kind=="video")
    assert variant.local.canonical_only and (variant.local.local_key,variant.local.local_route_version) not in NeironychOnly().routes
    prompt="Я"*20000
    assert snapshot.prepare("happywan",variant.id,snapshot.revision,prompt).exact_quote_body()=={"model":"happywan","prompt":prompt,"resolution":"480p","duration":4,"aspect_ratio":"9:16","generate_audio":False,"count":1}
    with pytest.raises(CatalogError):snapshot.prepare("happywan",variant.id,snapshot.revision,prompt+"Я")
    with pytest.raises(CatalogError):snapshot.prepare("happywan",variant.id,snapshot.revision,"😀"*20000)
    value["items"][1]["variants"][0]["settings"]["generate_audio"]=True
    assert [v.local.canonical_model for v in intersect(registry(value["items"]),REVIEWED+VIDEO_REVIEWED).variants]==["nano-banana-2"]


def seedance_registry():
    from apix_max.canonical_catalog import SEEDANCE_REVIEWED
    v=SEEDANCE_REVIEWED[0]
    return registry(video_registry()["items"]+[{"model_key":v.canonical_model,"provider_model":v.provider_model,"kind":"video","contract_revision":v.contract_revision,
      "variants":[{"mode":"text","settings":v.settings.wire(),"max_prompt_bytes":40000,"max_prompt_chars":None}]}])

def test_seedance_exact_product_upstream_and_full_canonical_prompt():
    from apix_max.canonical_catalog import SEEDANCE_REVIEWED,VIDEO_REVIEWED
    from apix_max.omni_candidates import advanced_candidates
    row=SEEDANCE_REVIEWED[0];_,legacy,route=advanced_candidates()[row.local_key]
    assert route.upstream_model=="seedance-2.5" and legacy.max_prompt==4000 and row.canonical_only
    assert {v.local.canonical_model for v in intersect(seedance_registry(),REVIEWED+VIDEO_REVIEWED).variants}=={"nano-banana-2","happywan"}
    snapshot=intersect(seedance_registry(),REVIEWED+SEEDANCE_REVIEWED)
    variant=next(v for v in snapshot.variants if v.local==row)
    assert variant.max_prompt_chars==40000 and variant.max_prompt_bytes==40000
    for prompt in ("a"*40000,"Я"*20000):
        assert snapshot.prepare(row.canonical_model,variant.id,snapshot.revision,prompt).exact_quote_body()=={"model":"bytedance/seedance-2-5","prompt":prompt,"resolution":"480p","duration":4,"aspect_ratio":"9:16","generate_audio":False,"count":1}
    with pytest.raises(CatalogError):snapshot.prepare(row.canonical_model,variant.id,snapshot.revision,"Я"*20001)
    with pytest.raises(CatalogError):snapshot.prepare(row.canonical_model,variant.id,snapshot.revision,"a"*40001)


def test_catalog_remote_cannot_expand_reviewed_byte_caps():
    from apix_max.canonical_catalog import SEEDANCE_REVIEWED,VIDEO_REVIEWED
    value=seedance_registry()
    for row in value["items"]:row["variants"][0]["max_prompt_bytes"]=65536
    snapshot=intersect(registry(value["items"]),REVIEWED+VIDEO_REVIEWED+SEEDANCE_REVIEWED)
    assert {v.local.canonical_model:v.max_prompt_bytes for v in snapshot.variants}=={"nano-banana-2":16000,"happywan":60000,"bytedance/seedance-2-5":40000}


def extra_photo_registry():
    from apix_max.canonical_catalog import EXTRA_PHOTO_REVIEWED
    rows=[model()]
    for spec in EXTRA_PHOTO_REVIEWED:
        row=model();row.update(model_key=spec.canonical_model,provider_model=spec.provider_model,contract_revision=spec.contract_revision)
        row["variants"][0].update(settings=spec.settings.wire(),max_prompt_bytes=20000 if spec.max_prompt_chars==5000 else 16000,max_prompt_chars=5000 if spec.max_prompt_chars==5000 else None)
        rows.append(row)
    return registry(rows)

def test_extra_photo_exact_muse_and_seedream_basic_mapping():
    from apix_max.canonical_catalog import EXTRA_PHOTO_REVIEWED
    from apix_max.model_policy import NeironychOnly
    value=extra_photo_registry();assert len(intersect(value).variants)==1
    snapshot=intersect(value,REVIEWED+EXTRA_PHOTO_REVIEWED)
    assert len(snapshot.variants)==3
    for local in EXTRA_PHOTO_REVIEWED:
        assert locally_verified(local) and local.canonical_only
        assert (local.local_key,local.local_route_version) not in NeironychOnly().routes
        v=next(x for x in snapshot.variants if x.local==local)
        prompt="😀"*local.max_prompt_chars
        assert snapshot.prepare(local.canonical_model,v.id,snapshot.revision,prompt).exact_quote_body()=={"model":local.canonical_model,"prompt":prompt,**local.settings.wire()}
        with pytest.raises(CatalogError):snapshot.prepare(local.canonical_model,v.id,snapshot.revision,prompt+"😀")
    value["items"][-1]["variants"][0]["settings"]["quality"]="1K"
    assert {v.local.canonical_model for v in intersect(registry(value["items"]),REVIEWED+EXTRA_PHOTO_REVIEWED).variants}=={"nano-banana-2","muse-image-2"}


def gpt_registry():
    from apix_max.canonical_catalog import GPT_PHOTO_REVIEWED
    rows=[model()]
    for spec in GPT_PHOTO_REVIEWED:
        row=model();row.update(model_key=spec.canonical_model,provider_model=spec.provider_model,contract_revision=spec.contract_revision)
        row["variants"][0]["settings"]=spec.settings.wire();rows.append(row)
    return registry(rows)

def test_gpt_2k_exact_canonical_only_legacy_shapes_unchanged():
    from apix_max.canonical_catalog import GPT_PHOTO_REVIEWED
    from apix_max.model_policy import NeironychOnly
    value=gpt_registry();assert len(intersect(value).variants)==1
    snapshot=intersect(value,REVIEWED+GPT_PHOTO_REVIEWED);assert len(snapshot.variants)==3
    for local in GPT_PHOTO_REVIEWED:
        assert locally_verified(local) and local.canonical_only
        assert (local.local_key,local.local_route_version) not in NeironychOnly().routes
        v=next(x for x in snapshot.variants if x.local==local)
        assert v.max_prompt_chars==4000 and v.max_prompt_bytes==16000
        assert snapshot.prepare(local.canonical_model,v.id,snapshot.revision,"😀"*4000).exact_quote_body()=={"model":local.canonical_model,"prompt":"😀"*4000,"quality":"2K","aspect_ratio":"1:1","count":1}
    value["items"][1]["variants"][0]["settings"]["quality"]="1K"
    value["items"][2]["variants"][0]["settings"]={"quality":"4K","aspect_ratio":"16:9","count":1}
    assert [v.local.canonical_model for v in intersect(registry(value["items"]),REVIEWED+GPT_PHOTO_REVIEWED).variants]==["nano-banana-2"]
