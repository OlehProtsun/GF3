from __future__ import annotations
import copy,hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from gfctl.adapters import backup_catalog as c
from gfctl.core.backup_fs import mkdir
from gfctl.core.lab import Blocked
class Catalogue(unittest.TestCase):
 def setUp(self):
    self.root=Path(self.enterContext(tempfile.TemporaryDirectory()));self.root.chmod(0o700);self.work=mkdir(self.root,"work")
    self.head={"format":1,"host_id":"lab-a","instance":"a"*32,"copies":{},"sources":{}}
    self.all={}
 def put(self,n,compact=True):
    k="gf-"+hashlib.sha256(str(n).encode()).hexdigest()[:32];pin=hashlib.sha256(("file-"+str(n)).encode()).hexdigest()
    src={"host_id":"lab-a","instance":"a"*32,"release":"a"*40,"image_digest":"sha256:"+"b"*64,"original_metadata":str(n)}
    self.head["copies"][k]=pin;self.head["sources"][k]=src;self.head["latest_capture"]={"id":k,"manifest_sha256":pin}
    self.all[k]=[pin,src]
    if compact:c.compact(self.work,self.head)
    return k
 def test_multi_page_immutable_ledger_preserves_every_original_source(self):
    ids=[self.put(i) for i in range(330)]
    self.assertLessEqual(len(self.head["copies"]),128);self.assertLess(len(c.canon(self.head)),c.MAX_HEAD_BYTES)
    self.assertTrue(set(ids[-64:])<=set(self.head['copies']));h=c.header(self.head)
    self.assertEqual(len(self.head["copies"])+h["total_archived"],330);pages=len(h["segments"])+1
    all_ids=[k for page in range(pages) for k in c.page(self.work,self.head,page)["copies"]]
    self.assertEqual(set(all_ids),set(self.all));self.assertEqual(len(all_ids),len(self.all))
    for k in self.all:self.assertEqual(list(c.entry(self.work,self.head,k)),self.all[k])
    for n in (-1,pages,True):
        with self.assertRaises((ValueError,Blocked)):c.page(self.work,self.head,n)
 def test_interruption_does_not_authorize_unpublished_page_and_retry_preserves_contents(self):
    self.all.clear()
    for i in range(129):self.put(i,compact=False)
    before=copy.deepcopy(self.head);original=c.sealed;n=[0]
    def fail(p,b):
        n[0]+=1
        if n[0]==4:raise OSError("synthetic filesystem interruption")
        return original(p,b)
    with patch.object(c,"sealed",side_effect=fail),self.assertRaises(OSError):c.compact(self.work,copy.deepcopy(self.head))
    self.assertNotIn("catalog",self.head);self.assertEqual(self.head,before);c.compact(self.work,self.head)
    for k in before["copies"]:self.assertEqual(list(c.entry(self.work,self.head,k)),self.all[k])
 def test_a_different_or_modified_immutable_segment_is_refused(self):
    ids=[self.put(i) for i in range(130)];k=next(k for k in ids if k not in self.head['copies'])
    loc=self.work/"installed-catalog"/"locators"/k[3:5]/(k+".json");sha=json.loads(loc.read_bytes())['segment']
    segment=self.work/"installed-catalog"/"pages"/(sha+".json")
    segment.write_bytes(segment.read_bytes()+b" ")
    with self.assertRaisesRegex(ValueError,"checksum"):c.entry(self.work,self.head,k)
 def test_exact_capacity_stops_before_capture_without_retention(self):
    self.head['format']=2
    self.head["catalog"]={"version":1,"total_archived":c.MAX_SEGMENTS*c.BATCH,"segments":{f"{n:064x}":c.BATCH for n in range(c.MAX_SEGMENTS)}}
    for i in range(c.BATCH*2):self.put(i,compact=False)
    with self.assertRaisesRegex(ValueError,"bound"):c.reserve(self.head)
if __name__=="__main__":unittest.main()
