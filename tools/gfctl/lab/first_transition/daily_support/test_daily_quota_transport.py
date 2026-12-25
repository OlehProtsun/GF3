"""Offline function contracts for the external GET-only quota transport. No credentials or live HTTP."""
import contextlib
import hashlib
import importlib.util
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError,URLError
from urllib.request import Request

HERE=Path(__file__).resolve().parent
def load(n,path):
    spec=importlib.util.spec_from_file_location(n,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
r=load('daily_rest_test',HERE/'daily_rest.py')
class Reply(io.BytesIO):
    def __init__(self,url,headers,body=b'{}',status=200):
        super().__init__(body);self.u=url;self.headers=headers;self.status=status
    def geturl(self):return self.u
class TransportContract(unittest.TestCase):
    def setUp(self):
        self.now=int(time.time())
        self.headers={'X-RateLimit-Limit':'5000','X-RateLimit-Reset':str(self.now+90),'X-RateLimit-Resource':'core','X-RateLimit-Remaining':'4999'}
        self.url=r.BASE+r.REF;self.token='github_pat_'+'x'*26
    def invoke(self,offer, *, url=None, auth=True, method='GET'):
        seen=[]
        def fetch(req,timeout):
            seen.append(req)
            if isinstance(offer,BaseException):raise offer
            return offer
        opener=type('Direct',(),{'open':staticmethod(fetch)})()
        self.seen=seen
        with patch.object(r,'_token',return_value=self.token) as cred, patch.object(r,'build_opener',return_value=opener) as opened:
            out=r.Transport('owner' if auth else 'stock-reserve').open(Request(url or self.url,method=method))
            self.assertEqual(opened.call_count,1);self.assertEqual(opened.call_args.args[0].proxies,{})
            self.assertIsNone(opened.call_args.args[1].redirect_request(None))
            self.assertEqual(cred.call_count,int(auth))
            return out
    def test_correct_read_only_fresh_response(self):
        result=self.invoke(Reply(self.url,self.headers,b'{"observed":true}'))
        self.assertEqual(result.read(),b'{"observed":true}');self.assertEqual(result.geturl(),self.url)
        self.assertEqual(self.seen[0].get_method(),'GET');self.assertEqual(self.seen[0].get_header('Authorization'),'Bearer '+self.token)
        self.assertNotIn(self.token,str(result));self.assertNotIn(self.token,self.seen[0].full_url)
    def test_anon_probe_never_carries_token(self):
        h={**self.headers,'X-RateLimit-Limit':'60','X-RateLimit-Remaining':'59'}
        self.invoke(Reply(self.url,h),auth=False);self.assertIsNone(self.seen[0].get_header('Authorization'))
    def check_hold(self,offer,fragment,**kw):
        with self.assertRaises(r.Hold) as e:self.invoke(offer,**kw)
        self.assertIn(fragment,str(e.exception));self.assertNotIn(self.token,str(e.exception));self.assertLessEqual(len(self.seen),1)
    def test_primary_403_respects_reset(self):
        self.check_hold(HTTPError(self.url,403,'not logged',{**self.headers,'X-RateLimit-Remaining':'0'},io.BytesIO()),'limited_or_forbidden')
    def test_secondary_403_and_429_respect_retry_no_loop(self):
        for code in (403,429):
            with self.subTest(code=code):self.check_hold(HTTPError(self.url,code,'',{'Retry-After':'72'},io.BytesIO()),'retry_after_s=72')
    def test_rate_wait_uses_longer_header_or_future_http_date(self):
        from email.utils import formatdate
        self.assertEqual(r._wait({'X-RateLimit-Remaining':'0','X-RateLimit-Reset':str(self.now+300),'Retry-After':'7'},self.now),300)
        self.assertEqual(r._wait({'Retry-After':formatdate(self.now+12,usegmt=True)},self.now),12)
        self.assertEqual(r._wait({'Retry-After':'7200'},self.now),3601)
    def test_401_5xx_timeout_incomplete_http_never_retry(self):
        import http.client
        for exc,msg in [(HTTPError(self.url,401,'private server detail',{},io.BytesIO()),'http_refused'),(HTTPError(self.url,503,'',{},io.BytesIO()),'server_unavailable'),(URLError('fixture'),'connection_unavailable'),(TimeoutError(),'connection_unavailable'),(http.client.IncompleteRead(b''),'connection_unavailable')]:
            with self.subTest(exc=type(exc).__name__):self.check_hold(exc,msg)
    def test_too_little_authenticated_budget(self):
        self.check_hold(Reply(self.url,{**self.headers,'X-RateLimit-Remaining':'12'}),'insufficient_headroom')
    def test_missing_dubious_or_anon_headers_on_auth_path(self):
        for h in [{},{**self.headers,'X-RateLimit-Resource':'search'},{**self.headers,'X-RateLimit-Remaining':'5001'},{**self.headers,'X-RateLimit-Limit':'60','X-RateLimit-Remaining':'59'},{**self.headers,'X-RateLimit-Reset':str(self.now-90)}]:
            with self.subTest(h=h):self.check_hold(Reply(self.url,h),'unknown_quota')
    def test_redirect_unbounded_empty_or_inexact_read_count(self):
        self.check_hold(Reply(self.url+'/other',self.headers),'unexpected_response')
        self.check_hold(Reply(self.url,self.headers,status=302),'unexpected_response')
        self.check_hold(Reply(self.url,self.headers,b''),'invalid_size')
        self.check_hold(Reply(self.url,self.headers,b'0'*(r.MAX_BODY+1)),'invalid_size')
    def test_only_exact_policy_urls_no_write_no_external_credential(self):
        for url in ['https://unrelated.invalid/', r.BASE+'issues',r.BASE+r.REF+'?read=1',r.BASE+'actions/runs/0/attempts/1/jobs?per_page=100',r.BASE+'actions/workflows/306281689/runs?branch=other',r.BASE+r.REF+'#x',r.BASE+'git/ref/heads/master']:
            with self.subTest(url=url):
                self.check_hold(Reply(self.url,self.headers),'denied_',url=url);self.assertFalse(self.seen)
        self.check_hold(Reply(self.url,self.headers),'denied_method',method='POST');self.assertFalse(self.seen)
    def test_default_no_token_no_network_and_no_fallback(self):
        with patch.object(r,'_token_file',return_value=HERE/'no-such-fixture'),patch.object(r,'build_opener',side_effect=AssertionError('no request')) as op,self.assertRaisesRegex(r.Hold,'credential_unavailable'):
            r.Transport('owner').open(Request(self.url))
        op.assert_not_called()
    def test_posix_secret_no_symlinks_hardlinks_permissive_or_classic_token(self):
        with tempfile.TemporaryDirectory(dir=HERE) as n:
            path=Path(n)/'synthetic';path.write_text(self.token+'\n');path.chmod(0o600)
            with patch.object(r,'_token_file',return_value=path):
                self.assertEqual(r._token('owner'),self.token)
                path.chmod(0o644)
                with self.assertRaisesRegex(r.Hold,'credential_permissions'):r._token('owner')
                path.chmod(0o400);hard=path.with_name('duplicate');os.link(path,hard)
                with self.assertRaisesRegex(r.Hold,'credential_permissions'):r._token('owner')
                hard.unlink();path.chmod(0o600);path.write_bytes(b'ghp_' + b'X'*30)
                with self.assertRaisesRegex(r.Hold,'requires_fine_grained'):r._token('owner')
            link=path.with_name('link');link.symlink_to(path)
            with patch.object(r,'_token_file',return_value=link),self.assertRaises(r.Hold):r._token('owner')
    def test_wrappers_pin_only_exact_source_bytes(self):
        owner=load('owner_pins',HERE/'daily-admission.py');publisher=load('publisher_pins',HERE/'publisher_image.py');site=load('site_pins',HERE/'site_image_import.py');receiver=load('receiver_pins',HERE/'daily-inbox-receive.py');prep=load('prep_pins',HERE/'prepare_canonical.py')
        self.assertEqual(owner.dependency('daily_rest.py'),(HERE/'daily_rest.py').read_bytes());owner.dependency('daily-site-observe.py');owner.dependency('daily-stage-admission.py')
        self.assertEqual(site.SOURCE_SHA,prep.SOURCE_SHA);self.assertEqual(site.SOURCE_SHA,hashlib.sha256((HERE/'publisher_image.py').read_bytes()).hexdigest());self.assertEqual(receiver.IMPORT_SHA,hashlib.sha256((HERE/'site_image_import.py').read_bytes()).hexdigest())
        self.assertEqual(publisher.rest_transport().BASE,r.BASE)
    def test_status_strings_private_payload_does_not_cross_ssh(self):
        self.assertEqual(r.describe(RuntimeError(self.token)), '')
        self.assertEqual(r.describe(r.Hold('unknown_quota')),'GFCTL_QUOTA_HOLD unknown_quota retry_after_s=0')
if __name__=='__main__':unittest.main(verbosity=2)
