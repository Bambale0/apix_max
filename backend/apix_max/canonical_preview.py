"""Mount only the reviewed owner read/link surface alongside independent MAX."""
import os
import re
from fastapi import APIRouter
from fastapi.routing import APIRoute
from .canonical_client import CanonicalClient, Config

ROUTES={
    ("/api/v1/canonical/me","GET"),
    ("/api/v1/canonical/feed","GET"),
    ("/api/v1/canonical/media","POST"),
    ("/api/v1/canonical/links/challenges","POST"),
    ("/api/v1/canonical/links/challenges/{ident}","GET"),
    ("/api/v1/canonical/links/challenges/{ident}/confirm","POST"),
    ("/api/v1/canonical/links/challenges/{ident}/cancel","POST"),
}


def preview_configuration(store,context,client,owner,env=os.environ):
    if any(key.startswith("APIX_MAX_CANONICAL_") and key.endswith("_ENABLED")
           and key!="APIX_MAX_CANONICAL_PREVIEW_ENABLED" and value=="1" for key,value in env.items()):
        raise ValueError("Read preview cannot coexist with other canonical gates")
    injected=client is not None or owner is not None
    if injected:
        if env.get("APIX_MAX_CANONICAL_PREVIEW_ENABLED")=="1" or client is None or type(owner) is not int or store.engine.dialect.name!="sqlite":
            raise ValueError("Synthetic read preview requires explicit isolated owner and client")
    else:
        raw=env.get("APIX_MAX_CANONICAL_PREVIEW_OWNER_MAX_ID","")
        if env.get("APIX_MAX_CANONICAL_PREVIEW_ENABLED")!="1" or context is None or not re.fullmatch(r"[1-9][0-9]{0,18}",raw):
            raise ValueError("Read preview requires dedicated approved preprod owner")
        owner=int(raw)
    if type(owner) is not int or not 1<=owner<2**63 or context is not None and owner!=context.owner_max_id:
        raise ValueError("Invalid read preview owner scope")
    return owner,client if injected else CanonicalClient(Config.from_env(env))


def mount_owner_read_preview(app,settings,store,client,owner):
    from .canonical_app import create_read_app
    read=create_read_app(settings,store,client,owner_max_id=owner)
    router=APIRouter()
    found=set()
    for route in read.routes:
        if not isinstance(route,APIRoute):continue
        keys={(route.path,method) for method in route.methods}
        if keys and keys<=ROUTES:
            router.routes.append(route)
            found.update(keys)
    if found!=ROUTES:
        client.close()
        raise RuntimeError("Canonical read preview route inventory changed")
    app.include_router(router)
    app.add_event_handler("shutdown",client.close)
