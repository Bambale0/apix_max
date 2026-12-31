"""Opt-in standalone MAX test runtime; merchant admission requires explicit reviewed preproduction configuration."""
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
    from .canonical_client import enabled
    if enabled():return create_app(settings,store)
    if os.environ.get("MAX_DEDICATED_PREPROD")=="1":
        from .preprod_runtime import configuration
        ctx=configuration(store,os.environ)
        bank = TbankRuntime.from_env(os.environ)
        admission_bank = bank if os.environ.get("MAX_DEDICATED_PREPROD_TBANK") == "1" else TbankRuntime.from_env({})
        return create_app(settings,store,generation_enabled=True,bot_flows_enabled=True,bot_media_enabled=True,bot_delivery_enabled=True,
                          preview_reference_hosts=download_hosts(),preprod_context=ctx,native_card_previews_enabled=True,
                          library_enabled=True,trends_enabled=True,publication_enabled=True,repeat_enabled=True,
                          user_admin_enabled=True,operations_admin_enabled=True,finance_admin_enabled=True,manual_credit_test_enabled=True,
                          payments_enabled=False,payment_admin_enabled=False,tbank_runtime=admission_bank,
                          tbank_callback_runtime=bank,
                          referrals_enabled=False,referral_commissions_enabled=False,referral_admin_enabled=False,
                          referral_risk_enabled=False,referral_risk_review_enabled=False,referral_review_enabled=False,
                          lava_refund_inbox=LavaRefundInbox(store,merchant_ref=None,secret="",enabled=False))
    return create_app(settings, store, bot_flows_enabled=True, test_model_preview_enabled=True, preview_reference_hosts=download_hosts(), native_card_previews_enabled=True, library_enabled=True,
                      trends_enabled=True, publication_enabled=True,
                      payments_enabled=False, payment_admin_enabled=False,
                      tbank_runtime=TbankRuntime.from_env({}), referrals_enabled=False,
                      referral_commissions_enabled=False, referral_admin_enabled=False,
                      referral_risk_enabled=False, referral_risk_review_enabled=False,
                      referral_review_enabled=False, user_admin_enabled=False,
                      operations_admin_enabled=False, finance_admin_enabled=False,
                      lava_refund_inbox=LavaRefundInbox(store, merchant_ref=None, secret='', enabled=False))
