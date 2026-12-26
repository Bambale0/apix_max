"""Separate KIE Market worker gates; offline credentials never leave the worker."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping
from .kie_market import MarketImageRoute,MarketVideoRoute,market_routes
from .payment_runtime import reviewed_host

LIVE_DISPATCH_VERIFIED=False
LIVE_RECOVERY_VERIFIED=False

@dataclass(frozen=True)
class KieRuntime:
    routes:Mapping[str,MarketImageRoute|MarketVideoRoute]
    result_hosts:frozenset[str]
    reviewed:bool
    dispatch_requested:bool
    recovery_requested:bool
    upload_reviewed:bool

    @classmethod
    def from_env(cls,env):
        selected={};known=market_routes()
        raw=env.get('MAX_GENERATION_KIE_ROUTE_ALLOWLIST','')
        if len(raw)>16384:raise ValueError('Route allowlist exceeds bound')
        for token in raw.split(',') if raw else []:
            if token!=token.strip() or token.count('@')!=1:raise ValueError('Exact model@route-version required')
            key,version=token.split('@');route=known.get(key)
            if route is None or route.version!=version or key in selected:raise ValueError('Unknown or duplicate Market route')
            selected[key]=route
        hosts=frozenset(h.strip() for h in env.get('MAX_GENERATION_KIE_RESULT_HOSTS','').split(',') if h.strip())
        if len(hosts)>20 or any(not reviewed_host(h) or h in ('api.kie.ai','kieai.redpandaai.co','tempfile.redpandaai.co') for h in hosts):raise ValueError('Exact reviewed CDN hosts required')
        upload_reviewed=env.get('MAX_GENERATION_KIE_UPLOAD_REVIEWED')=='1'
        return cls(MappingProxyType(selected),hosts,bool(selected and hosts and env.get('MAX_GENERATION_KIE_REVIEWED')=='1' and (not any(r.references for r in selected.values()) or upload_reviewed)),
            env.get('MAX_GENERATION_KIE_DISPATCH_ENABLED')=='1',env.get('MAX_GENERATION_KIE_RECOVERY_ENABLED')=='1',upload_reviewed)

    @property
    def scope(self):return frozenset((key,r.kind,r.version) for key,r in self.routes.items())

    @property
    def live_dispatch(self):return bool(LIVE_DISPATCH_VERIFIED and self.reviewed and self.dispatch_requested)

    @property
    def live_recovery(self):return bool(LIVE_RECOVERY_VERIFIED and self.reviewed and self.recovery_requested)
