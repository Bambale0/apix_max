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
    spec, route = happywan_candidate(expanded=True)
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


def media_preview_shapes(rows):
    """Allowlist UI controls only. Never serialize VerifiedModel wholesale."""
    media = [(row, spec) for row, spec in rows if row.kind in ('image', 'video')]
    result = []
    for row, spec in media:
        label = row.label
        if sum(r.kind == row.kind and r.label == row.label for r, _ in media) > 1:
            label += ' · ' + ('по фото' if 'image' in spec.modes and 'text' not in spec.modes else 'по описанию')
        result.append(dict(
            key=row.key, kind=row.kind, name=row.label, display_name=label,
            modes=spec.modes, aspect_ratios=spec.aspect_ratio,
            aspect_ratio_modes=spec.aspect_ratio_modes,
            aspect_ratio_min_refs=spec.aspect_ratio_min_refs,
            quality=spec.quality, quality_by_mode=spec.quality_by_mode,
            resolutions=spec.resolution, durations=spec.duration, counts=spec.counts,
            max_prompt=spec.max_prompt, max_refs=spec.max_refs,
            reference_kinds=spec.reference_kinds,
            reference_limits=spec.reference_limits,
            generate_audio_option=spec.generate_audio_option,
            audio_requires_visual=bool(spec.reference_policy and spec.reference_policy.audio_requires_visual),
            fixed_bundle_outputs=spec.fixed_bundle_outputs,
        ))
    return result
