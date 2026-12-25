"""Non-admin Windows interop; only random missing Credential target / in-memory record / temporary files.
Does not read or write the owner's credential entry; does not initialize network, git, or SSH."""
import ctypes, hashlib, importlib.util, io, json, os, sys, tempfile, uuid
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parent
def load(n,file):
    spec=importlib.util.spec_from_file_location(n,ROOT/file);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
def main():
    if os.name!='nt':raise SystemExit('Only a native disposable Windows test process can attest this result')
    r=load('quota_win_probe','daily_rest.py');owner=load('owner_win_probe','daily-admission.py')
    win=ctypes.WinDLL
    sentinel='gfctl-synthetic-credential-NOT-ENROLLED-'+uuid.uuid4().hex;assert sentinel!=r.WIN_TARGET
    with patch.object(r,'WIN_TARGET',sentinel):
        try:r._windows_token()
        except r.Hold as e:assert 'windows_credential_unavailable' in str(e)
        else:raise AssertionError('unexpected preexisting random target')
    # No real credential entry is created. Fill the production reader's actual CREDENTIALW layout
    # in memory behind two injected Win32 callbacks. Proves field and UTF-16LE decode.
    synthetic='github_pat_'+'Z'*30;keepers=[];calls=[]
    class EntryPoint:
        def __init__(self,fun):self.fun=fun
        def __call__(self,*args):return self.fun(self,*args)
    def read(fun,target,typ,flags,out):
        assert (target,typ,flags)==(r.WIN_TARGET,1,0);calls.append('synthetic-read')
        pc=fun.argtypes[-1]._type_;record=pc._type_();buf=ctypes.create_string_buffer(synthetic.encode('utf-16-le'))
        record.Type=1;record.TargetName=target;record.UserName='gfctl-readonly';record.Persist=2
        record.CredentialBlob=ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte));record.CredentialBlobSize=len(synthetic)*2
        ptr=ctypes.pointer(record);keepers.extend((record,buf,ptr));ctypes.cast(out,ctypes.POINTER(pc))[0]=ptr;return 1
    class Api:pass
    api=Api();api.CredReadW=EntryPoint(read);api.CredFree=EntryPoint(lambda f,entry:calls.append('synthetic-free'))
    def only_api(name,*,use_last_error,winmode):
        assert name=='Advapi32.dll' and use_last_error and winmode==0x800;return api
    with patch.object(ctypes,'WinDLL',side_effect=only_api):assert r._windows_token()==synthetic and calls==['synthetic-read','synthetic-free']
    # Real FlushFileBuffers/os.fsync + kernel32.MoveFileExW, same-directory NO REPLACE publication.
    with tempfile.TemporaryDirectory(prefix='gfctl-D1-windows-') as name:
        dest=Path(name)/'intent.json';owner.owner_record(dest,{'test':'fixture'});assert json.loads(dest.read_bytes())=={'test':'fixture'}
        try:owner.owner_record(dest,{'test':'replacement'})
        except OSError:pass
        else:raise AssertionError('new inode replaced an existing intent')
        assert json.loads(dest.read_bytes())=={'test':'fixture'}
    print('PASS native Windows: unique missing credential / in-memory UTF16 credential+free / write-through first publication / collision preserves original')
if __name__=='__main__':main()
