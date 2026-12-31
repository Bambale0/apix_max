import ssl
import certifi
import pytest
from apix_max.tbank_tls import acquiring_tls_context

def test_acquiring_tls_context_remains_strict_with_optional_reviewed_bundle():
    normal=acquiring_tls_context({})
    scoped=acquiring_tls_context({"MAX_PAYMENT_TBANK_CA_BUNDLE":certifi.where()})
    for context in (normal,scoped):
        assert context.check_hostname and context.verify_mode==ssl.CERT_REQUIRED
        assert context.cert_store_stats()["x509_ca"]>0
    assert scoped.cert_store_stats()["x509_ca"]>=normal.cert_store_stats()["x509_ca"]

def test_invalid_acquiring_ca_path_fails_closed(tmp_path):
    with pytest.raises(OSError):
        acquiring_tls_context({"MAX_PAYMENT_TBANK_CA_BUNDLE":str(tmp_path/"absent.pem")})
    p=tmp_path/"invalid.pem";p.write_text("not a certificate")
    with pytest.raises(OSError):
        acquiring_tls_context({"MAX_PAYMENT_TBANK_CA_BUNDLE":str(p)})
