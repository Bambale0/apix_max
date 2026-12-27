"""Read-only parameter previews for the isolated MAX test runtime.

The registry is derived from reviewed Neironych routes, never staged into the
billable catalog. A preview is not a quote, tariff or provider admission.
"""
from dataclasses import dataclass
from .catalog import load_seed
from .generation import VerifiedModel
from .model_policy import NeironychOnly
from .model_registry import load_candidates, candidate_routes
from .image_candidates import reviewed_image_candidates
from .omni_candidates import advanced_candidates, happywan_candidate
from .extra_candidates import candidates
from .text_candidates import text_candidates


@dataclass(frozen=True)
class PreviewModel:
    key: str
    kind: str
    label: str
    upstream: str
    version: str


def reviewed_previews():
    policy = NeironychOnly()
    _, variants = load_seed()
    labels = {v.key: v.display_name for v in variants}
    routes = candidate_routes()
    entries = {
        row['key']: (labels[row['key']], VerifiedModel.model_validate({
            **row['generation'], 'provider_route_version': row['version']
        }), routes[row['key']])
        for row in load_candidates()
    }
    for key, (_, spec, route) in {
        **reviewed_image_candidates(), **advanced_candidates()
    }.items():
        entries[key] = (labels[key], spec, route)
    spec, route = happywan_candidate()
    entries['happywan'] = (labels['happywan'], spec, route)
    for key, (label, spec, route, _, _) in candidates().items():
        entries[key] = (label, spec, route)
    for key, (_, label, _, spec, route) in text_candidates(
        actor_limit=1, global_limit=1
    ).items():
        entries[key] = (label, spec, route)

    return tuple(
        (PreviewModel(key, route.kind, label, route.upstream_model, route.version), spec)
        for key, (label, spec, route) in entries.items()
        if policy.routes.get((key, route.version)) == route
    )
