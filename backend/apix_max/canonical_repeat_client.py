"""NB2-only protected canonical feed repeat, no prompt or reference payload."""
from .canonical_pilot_client import PilotError,MODEL,valid_uuid,price,parse_time

def source_id(value):
    # Central Generation.id is positive int32; MAX routes carry decimal strings.
    if not isinstance(value,str) or not value.isascii() or not value.isdecimal() or value.startswith("0") or len(value)>10 or not 1<=int(value)<2**31:
        raise PilotError(404,"not_found")
    return int(value)

def revision(value):
    return type(value) is int and 0<=value<2**63

def availability(client,actor,source):
    ident=source_id(source)
    v=client._pilot_call(actor,"GET",f"/internal/v1/feed/{ident}/repeat/availability")
    if type(v.get("can_repeat")) is not bool or "source_revision" not in v:
        raise PilotError()
    if v["can_repeat"] and not revision(v["source_revision"]) or not v["can_repeat"] and v["source_revision"] is not None:
        raise PilotError()
    return {"can_repeat":v["can_repeat"],"source_revision":v["source_revision"]}

def quote(client,actor,source,expected_revision):
    ident=source_id(source)
    if not revision(expected_revision):raise PilotError(422,"invalid_body")
    v=client._pilot_call(actor,"POST",f"/internal/v1/feed/{ident}/repeat/quote",{"expected_revision":expected_revision})
    if not valid_uuid(v.get("quote_id")) or v.get("model")!=MODEL or type(v.get("source_id")) is not int or v["source_id"]!=ident or not revision(v.get("source_revision")) or v["source_revision"]!=expected_revision:
        raise PilotError()
    return {"quote_id":v["quote_id"],"credits":price(v.get("credits")),"expires_at":parse_time(v.get("expires_at"))}

def admit(client,actor,source,quote_id,request_key):
    from .canonical_pilot_client import REQUEST
    ident=source_id(source)
    if not valid_uuid(quote_id) or not isinstance(request_key,str) or not REQUEST.fullmatch(request_key):raise PilotError(422,"invalid_body")
    try:
        v=client._pilot_call(actor,"POST",f"/internal/v1/feed/{ident}/repeat/admit",{"quote_id":quote_id,"request_key":request_key})
        return client._receipt(v)
    except PilotError as error:
        # Exact pre-admission revision rejection: canonical repeat endpoint checks
        # existing accepted receipt first, so this code proves no accepted job.
        if (error.status,error.code)==(409,"feed_revision_conflict"):error.definite=True
        raise
