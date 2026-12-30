"""Explicit generation route selection. Offline evidence is not a live approval."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping
from .model_registry import candidate_routes
from .image_candidates import reviewed_image_candidates
from .omni_candidates import advanced_candidates,happywan_candidate,seedance25_audio_candidate
from .text_candidates import text_candidates
from .neironych import Route
from .payment_runtime import reviewed_host

# Pinned SDK lacks independent charge-finality proof for all outcomes. These
# are code-level release gates; an environment flag alone cannot bypass them.
# Runtime wiring is tested with injected mock adapters. Do not flip until
# documented account entitlement, exact billing and receipt review are done.
LIVE_DISPATCH_VERIFIED=False
LIVE_RECOVERY_VERIFIED=False


def route_registry():
    out={(key,route.version):route for key,route in candidate_routes().items()}
    for key,(_,_,route) in reviewed_image_candidates().items():out[key,route.version]=route
    for key,(_,_,route) in advanced_candidates().items():out[key,route.version]=route
    for legacy in (True,False):
        _,happy=happywan_candidate(legacy=legacy);out['happywan',happy.version]=happy
    _,happy=happywan_candidate(expanded=True);out['happywan',happy.version]=happy
    _,happy=happywan_candidate(expanded=True,edit=True);out['happywan',happy.version]=happy
    seed,_,audio=seedance25_audio_candidate();out[seed['key'],audio.version]=audio
    # Text route shape is independent of budget. Real sponsored quota is on
    # the versioned model contract, not invented by this worker.
    for key,(_,_,_,_,route) in text_candidates(actor_limit=1,global_limit=1).items():out[key,route.version]=route
    from .extra_candidates import candidates
    for key,(_,_,route,_,_) in candidates().items():out[key,route.version]=route
    return out


@dataclass(frozen=True)
class GenerationRuntime:
    routes: Mapping[str,Route]
    upload_hosts: frozenset[str]
    reviewed: bool
    dispatch_requested: bool
    recovery_requested: bool

    @classmethod
    def from_env(cls,env):
        from .model_policy import public_model_ids
        selected={};registry=route_registry();available=public_model_ids()
        raw=env.get('MAX_GENERATION_NEIRONYCH_ROUTE_ALLOWLIST','')
        if len(raw)>16384:raise ValueError('Route allowlist exceeds bound')
        for token in raw.split(',') if raw else []:
            if token!=token.strip() or token.count('@')!=1:raise ValueError('Use exact model@route-version list')
            key,version=token.split('@');route=registry.get((key,version))
            if route is None or route.upstream_model not in available or key in selected:raise ValueError('Unknown or duplicate reviewed route')
            selected[key]=route
        hosts=frozenset(part.strip() for part in env.get('MAX_GENERATION_NEIRONYCH_UPLOAD_HOSTS','').split(',') if part.strip())
        if len(hosts)>20 or any(not reviewed_host(host) for host in hosts):raise ValueError('Exact reviewed storage hosts required')
        reviewed=bool(selected and env.get('MAX_GENERATION_NEIRONYCH_REVIEWED')=='1')
        return cls(MappingProxyType(selected),hosts,reviewed,env.get('MAX_GENERATION_NEIRONYCH_DISPATCH_ENABLED')=='1',env.get('MAX_GENERATION_NEIRONYCH_RECOVERY_ENABLED')=='1')

    @property
    def scope(self):return frozenset((key,route.kind,route.version) for key,route in self.routes.items())

    @property
    def dispatch_ready(self):
        return bool(self.reviewed and self.dispatch_requested and (not any(route.omni_refs for route in self.routes.values()) or self.upload_hosts))

    @property
    def recovery_ready(self):return bool(self.reviewed and self.recovery_requested)

    @property
    def live_dispatch(self):return bool(LIVE_DISPATCH_VERIFIED and self.dispatch_ready)

    @property
    def live_recovery(self):return bool(LIVE_RECOVERY_VERIFIED and self.recovery_ready)
