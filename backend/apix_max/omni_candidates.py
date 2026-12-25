"""Second-version offline transport candidates. Never registered/activated by default."""
from .model_registry import load_candidates
from .generation import VerifiedModel
from .neironych import Route

def happywan_candidate():
    base=next(r for r in load_candidates() if r['key']=='happywan')
    version='sdk-d27b658-omni-v1:happywan'
    # Documented same-rate video-reference seconds; fractional durations measured
    # server-side, credits rounded to the smallest ledger unit. Actual confirmed
    # usage must match the admitted duration or settlement stays unconfirmed.
    generation=VerifiedModel.model_validate({**base['generation'],'provider_route_version':version,
        'modes':['text','image','video','audio'],'max_refs':50,'reference_kinds':['image','video','audio'],
        'reference_limits':{'image':50,'video':10,'audio':10},'max_reference_bytes':96*1024*1024,
        'pricing':'per_second_with_video_refs','generate_audio_option':True})
    route=Route('happywan','video','video',('duration','resolution','aspect_ratio'),version=version,
        omni_refs=True,require_billed_duration=True,generate_audio_option=True)
    return generation,route

def seedance25_transport_candidate():
    # The SDK documents all three reference arrays and caps 30/10/10/50.
    # No guessed edit/extend/draft tariff or input-video billing formula.
    # This route is transport-only until the exact admission/billing contract
    # is separately reviewed. The generic registry stays text-only.
    return Route('seedance-2.5','video','video',('duration','resolution','aspect_ratio'),
        version='sdk-d27b658-omni-transport-v1:seedance-2.5',omni_refs=True)
