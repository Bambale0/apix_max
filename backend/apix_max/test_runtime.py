"""Opt-in standalone test web runtime; never activates paid admission."""
import os
from .app import Settings, create_app
from .lava_refunds import LavaRefundInbox
from .db import Store
from .payment_runtime import TbankRuntime
from .preview_reference import download_hosts


def app():
    if os.environ.get('MAX_DEDICATED_TEST_RUNTIME') != '1':
        raise RuntimeError('Dedicated MAX test runtime is disabled')
    settings = Settings.from_env()
    if not settings.database_url.startswith('sqlite:////'):
        raise ValueError('Dedicated MAX testing requires a separate absolute SQLite path')
    store = Store(settings.database_url)
    return create_app(settings, store, bot_flows_enabled=True, test_model_preview_enabled=True, preview_reference_hosts=download_hosts(), native_card_previews_enabled=True, library_enabled=True,
                      trends_enabled=True, publication_enabled=True,
                      payments_enabled=False, payment_admin_enabled=False,
                      tbank_runtime=TbankRuntime.from_env({}), referrals_enabled=False,
                      referral_commissions_enabled=False, referral_admin_enabled=False,
                      referral_risk_enabled=False, referral_risk_review_enabled=False,
                      referral_review_enabled=False, user_admin_enabled=False,
                      operations_admin_enabled=False, finance_admin_enabled=False,
                      lava_refund_inbox=LavaRefundInbox(store, merchant_ref=None, secret='', enabled=False))
