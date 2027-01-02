"""One-shot expiry sweep, disabled unless explicitly enabled."""
import os
from .db import Store
from .media_upload import MediaUploads


def main():
    from .canonical_client import enabled
    if enabled():
        print('Legacy worker disabled in canonical-read mode',flush=True)
        return
    if os.environ.get('MAX_MEDIA_UPLOAD_SWEEP_ENABLED')!='1':
        print('MAX media upload sweep disabled')
        return
    print({'expired':MediaUploads(Store(os.environ['APIX_MAX_DATABASE_URL'])).sweep()})


if __name__=='__main__':main()
