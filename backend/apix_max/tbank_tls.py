"""Trust only reviewed acquiring CA material in the dedicated bank client."""
import ssl
import certifi

def acquiring_tls_context(env):
    # Match the default HTTPX trust roots; the optional, operator-mounted
    # acquiring CA certs extend only this client's context, not global trust.
    context=ssl.create_default_context(cafile=certifi.where())
    bundle=env.get("MAX_PAYMENT_TBANK_CA_BUNDLE","").strip()
    if bundle:
        context.load_verify_locations(cafile=bundle)
    return context
