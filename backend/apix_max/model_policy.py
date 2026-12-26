"""APIX MAX offers only exact Neironych routes present in the reviewed public catalog.

Read-only snapshot of the public, unauthenticated catalog. A new catalog entry
is not automatically admitted: its typed model contract, source tariffs and
route version must be reviewed. No external API or credentials at application
startup; refresh the snapshot and review availability before release.
"""
import json
import re
from pathlib import Path
from types import MappingProxyType

SNAPSHOT=Path(__file__).with_name('data')/'neironych_public_models.json'

def public_model_ids():
    data=json.loads(SNAPSHOT.read_text())
    ids=data.get('models')
    if (data.get('schema_version')!=1 or data.get('source')!='https://api.xn--e1aikcel5c5a.online/v1/models'
        or not isinstance(ids,list) or not 1<=len(ids)<=500 or any(not isinstance(i,str) or not re.fullmatch(r'[a-z0-9][a-z0-9.\-]{0,127}',i) for i in ids) or len(set(ids))!=len(ids)):
        raise ValueError('Unreviewed Neironych catalog snapshot')
    return frozenset(ids)

class NeironychOnly:
    def __init__(self):
        # Deferred imports avoid circular dependencies with catalog/staging.
        from .generation_runtime import route_registry
        from .model_registry import load_candidates
        ids=public_model_ids()
        self.routes=MappingProxyType({(k,v):r for (k,v),r in route_registry().items() if r.upstream_model in ids})
        self.base_keys=frozenset(k for k,_ in self.routes)
        self.tier_keys=frozenset(t['source_key'] for row in load_candidates() if row['key'] in self.base_keys for t in row['evidence'].values())
        self.catalog_keys=self.base_keys|self.tier_keys

    def allows(self,row):
        if row is None:return False
        from .extra_candidates import candidates,priced_contract
        entry=candidates().get(row.key)
        if entry is not None:
            try:
                expected=priced_contract(row.key,row.contract['generation'][entry[3]])
            except (KeyError,TypeError,ValueError):return False
            if row.contract!=expected:return False
        provider=row.contract.get('provider');spec=row.contract.get('generation')
        if not isinstance(provider,dict) or not isinstance(spec,dict) or spec.get('verified') is not True:return False
        version=spec.get('provider_route_version')
        if not isinstance(version,str):return False
        route=self.routes.get((row.key,version))
        return bool(route and row.kind==route.kind and provider=={'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version})

    def listed(self,row):
        # Unstaged reviewed source rows are visible only as disabled metadata;
        # direct provider routes remain excluded even if accidentally enabled.
        if row.key not in self.catalog_keys:return False
        from .extra_candidates import candidates,pending_contract
        if row.key in candidates():return self.allows(row) or (not row.enabled and row.contract==pending_contract(row.key))
        if row.key not in self.base_keys:return not row.enabled and not row.contract.get('provider') and not row.contract.get('generation')
        return self.allows(row) or (not row.enabled and not row.contract.get('provider') and not row.contract.get('generation'))
