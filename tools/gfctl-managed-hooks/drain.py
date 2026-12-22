"""Pure boot separation check for future separately authorized managed hook publication.

This component neither emits a publisher/runtime receipt nor changes ownership.
It must be integrated into the existing activation plan after independent publish/drain admission.
"""
from stage import decode, need, pattern, sha, HEX32, HEX40, HEX64

KIND='gf3-live-installed-hook-commissioning/1'
PUBLISHED='HOOK_GENERATION_DURABLE_V1_ONLY'


def cold_boundary(raw,*,machine_sha256,installed_review_sha256,installed_layout_sha256,boot_sha256,owner,idle):
    """Only a complete post-publication receipt can witness old-boot process drain.

    This is not a trusted receipt reader, an ingress audit or an activation
    grant. Call from the existing signed, locked production activation path
    after opening the independently written exact protected publisher receipt and
    independently observing the current libexec/config/stock state.
    """
    d=decode(raw)
    pins={'machine_sha256':machine_sha256,'installed_review_sha256':installed_review_sha256,
          'installed_layout_sha256':installed_layout_sha256}
    need(all(pattern(HEX64,v) and v!='0'*64 for v in (*pins.values(),boot_sha256)) and owner=='v1' and idle is True,
         'current-v1-owner-or-machine-unverified')
    fixed={'kind':KIND,'result':PUBLISHED,'owner':'v1','durable':True,'writer_authorized':False,
           'service_start':False,**pins}
    need(set(d)==set(fixed)|{'request','source','publishing_boot_sha256','managed_publish_plan_sha256'}
         and all(d[k]==v for k,v in fixed.items()) and d['durable'] is True and d['writer_authorized'] is False
         and d['service_start'] is False and pattern(HEX32,d['request']) and d['request']!='0'*32
         and pattern(HEX40,d['source']) and pattern(HEX64,d['publishing_boot_sha256'])
         and d['publishing_boot_sha256']!='0'*64 and pattern(HEX64,d['managed_publish_plan_sha256'])
         and d['managed_publish_plan_sha256']!='0'*64,'missing-exact-post-publication-proof')
    need(d['publishing_boot_sha256']!=boot_sha256,'same-boot-legacy-drain-unproven')
    return {'result':'EARLIER_BOOT_DRAIN_WITNESSED','publication_sha256':sha(raw),'source':d['source'],
            'activation_authorized':False,'separate_activation_approval_needed':True}
