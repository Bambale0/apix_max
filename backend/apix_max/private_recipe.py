"""Server-owned service recipe privacy classification."""
def is_service_recipe(job):
    payload=getattr(job,'payload',None)
    return isinstance(payload,dict) and payload.get('service_id')=='pinterest'
