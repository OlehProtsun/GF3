"""One-host, same-schema rollback of the exact last two independently attested daily deployments.

Only supplies evidence to the stock transaction. No generic Git, data restore, Docker control or service mutation.
"""
from __future__ import annotations

import os
from functools import wraps
from contextlib import closing
from pathlib import Path
import time

from gfctl.adapters import single_host_rollback as rb, ssh_managed_site as s
from gfctl.core import backup_fs as fs


def projection(r,subject):
    from gfctl.adapters import ssh_daily_site as d
    e=subject['source']; p=d.image_profile(r,e); proved=subject['review']['proof']
    s.need(all(p[k]==proved[k] for k in ('target','release_image_id','platform_digest','config_digest','id_semantics','rootfs_sha256'))
           and p['release_image_id']==subject['landed']['site']['image']['runtime_image_id'] and p['rootfs_sha256']==e['rootfs_sha256'])
    return {'release':e['target_sha'],'runtime_image_id':p['release_image_id'],'platform_digest':p['platform_digest'],
        'id_semantics':p['id_semantics'],'config_digest':p['config_digest'],'rootfs_chain_sha256':'sha256:'+p['rootfs_sha256']}


def historical_prior(ctrl,prep,folder,release,grant):
    """Follow a prior *landed* stock rollback to its original attested image. Never select Git or replay."""
    root=prep.release.STATE; path=s._m(folder,root,'release',release)
    seen=set();image=None
    for _ in range(32):
        m=s.read(path/'release.json');s.need(m['sha']==release and path.name not in seen);seen.add(path.name)
        if 'managed_image_rollback' not in m:
            prior=s.subject(ctrl,prep,path,grant)
            s.need(image is None or prior['landed']['site']['image']['runtime_image_id']==image)
            return prior
        rid=m['managed_image_rollback'];state=ctrl.load();row=state['requests'].get(rid,{})
        s.need(rb.stock.exact(rid,32) and row.get('action')==rb.ACTION and row.get('status')=='rollback-completed' and
               row['generation']==state['generation'] and state['owner']=='v2')
        rv,entries=rb._read(ctrl,row,rid);_,n,_=rb._valid(rv);out=rb._finish(ctrl,rv,row,entries,None,None,commit=False)
        rt=rb.Installed(ctrl)
        s.need(path==rt.candidate(n) and out['target']==release and m['source_sha']==out['source'] and
               m['qualification_sha256']==n['qualification'] and (image is None or image==out['image_id']))
        rt.verify_candidate(n);image=out['image_id']
        source=s.subject(ctrl,prep,s._m(root/n['source_bundle'],root,'release',out['source']),grant)
        s.need(source['before']['release']==release and source['landed']['site']['image']['runtime_image_id']==n['source_id'])
        path=s._m(root/source['before']['bundle'],root,'release',release)
    raise s.Blocked('unbounded historical rollback chain; no live action')

def current_pair(ctrl,prep,grant,review=None):
    r=prep.release
    if review is None:
        folder,m=prep.active_release();s.need(m['sha']==prep.check_checkout() and 'managed_image_rollback' not in m,
            'no new reverse prior after a completed rollback; deploy a corrected release instead')
    else: folder=s._m(r.STATE/review['source_bundle'],r.STATE,'release',review['source'])
    source=s.subject(ctrl,prep,folder,grant)
    before=source['before'];target=historical_prior(ctrl,prep,r.STATE/before['bundle'],before['release'],grant)
    a,b=source['source'],target['source'];s.need(source['transaction']['previous']==s.read(folder/'release.json')['previous'])
    prev=Path(source['transaction']['previous']);s.need(prev.parent==r.STATE and rb.images.match(rb.images.TAG,prev.name)
        and r.protected_json(prev/'release.json')['sha']==b['target_sha'] and source['review']['before']==b['target_sha'])
    sr,tr=projection(r,source),projection(r,target)
    s.need(rb.images._projection('gf3-gf3-app:'+prev.name)[0]==tr['runtime_image_id'] and
           all(sr[k]!=tr[k] for k in ('release','platform_digest','runtime_image_id','config_digest')))
    rb.git_pair(r.git,a['target_sha'],b['target_sha'],a['tree'],b['tree'])
    fp=r.migration_fingerprint(r.ROOT,a['target_sha'])
    s.need(fp==r.migration_fingerprint(r.ROOT,b['target_sha']) and
           a['ef_history_sha256']==b['ef_history_sha256'] and a['ef_catalog_sha256']==b['ef_catalog_sha256'] and
           a['ef_migration_count']==b['ef_migration_count'] and source['review']['proof']['schema']==target['review']['proof']['schema'],
           'cross-schema or incompatible retained image: no data rewind')
    return source,target,sr,tr,fp


def _data_digest(tool,folder):
    media=folder/tool.MEDIA_DIRECTORY
    return {f.name:tool.digest_file(f) for f in media.iterdir()}


def drill(ctrl,prep,sr,tr,source,target,req):
    from gfctl.adapters import ssh_daily_deploy as daily, ssh_daily_site as ds
    import shutil
    r=prep.release;db=r.maintenance_database('gf3-data'); before=rb.data.proof(db); gate=r.same_host_module()
    r.docker_data_users(db,'gf3-data',{r.container('gf3-app')['Id']});ds.writer(r,db)
    expected=source['review']['proof']; s.need(gate._startup_catalog(db)==(expected['schema'],source['source']['ef_history_sha256']))
    tool=r.maintenance_tool(sr['release'],Path(prep.__file__).absolute());ds.reserve(r,db,tool)
    ids=tuple(tool.migration_ids(r.git,sr['release']));s.need(ids==tuple(tool.migration_ids(r.git,tr['release'])))
    with daily._proof_lease(r,req,target['source']) as base:
        backup=fs.mkdir(base,'restore');r.backup(backup,'gf3-data',db,tool);tool.verify_backup_bundle(backup)
        full=fs.mkdir(base,'all-media');tool.copy_media_snapshot(backup/'SQLite.db',db.parent/tool.MEDIA_DIRECTORY,full/tool.MEDIA_DIRECTORY,full=True)
        samples=[]
        for label,sub,slot in [('current',source,sr),('previous',target,tr)]:
            image=slot['runtime_image_id']; e=sub['source']; compiled=ds.catalog(r,image,ids,req)
            import json
            s.need(s.sha(json.dumps(compiled,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode('utf-8'))==e['ef_catalog_sha256'])
            root=fs.mkdir(base,label);data=fs.mkdir(root,'data');shutil.copyfile(backup/'SQLite.db',data/'SQLite.db');(data/'SQLite.db').chmod(0o600)
            tool.copy_media_snapshot(backup/'SQLite.db',full/tool.MEDIA_DIRECTORY,data/tool.MEDIA_DIRECTORY,full=True)
            run=ds.clone_run(r,root,image,data,sub['review']['proof'],req);tool.checkpoint_for_read_only_health(data/'SQLite.db')
            tool.verify_migration(backup/'SQLite.db',data/'SQLite.db',ids,ids,())
            s.need(type(run) is dict and stockid(run.get('container')) and run['image']==image and run['http_health'] is True and run['db_can_connect'] is True
                   and gate._startup_catalog(data/'SQLite.db',fenced=True)==(expected['schema'],e['ef_history_sha256']) and
                   _data_digest(tool,data)==_data_digest(tool,full))
            samples.append(run)
        tool.verify_backup_bundle(backup);s.need(samples[0]['container']!=samples[1]['container'])
    ds.writer(r,db);s.need(rb.data.proof(db)==before,'business data changed while rehearsing rollback; no stop dispatched')
    return {'before':samples[0],'after':samples[1],'data':before,'issued':int(ctrl.now())}


def stockid(value): return rb.stock.exact(value,64)


def _admission(fn):
    @wraps(fn)
    def checked(*args,**kwargs):
        try: return fn(*args,**kwargs)
        except s.Blocked: raise
        except Exception as exc:
            # Stock native helpers raise private exception types. No partial result authorizes a live step.
            raise s.Blocked("retained rollback evidence unavailable or inconsistent; no new action") from exc
    return checked


class Managed(rb.Installed):
    """Use the prior stock transaction in full. Replace ONLY its external evidence supplier."""
    @_admission
    def claim(self,request,native=None):
        s.need(rb.stock.exact(request,32));p=self.prep;r=self.r;grant=s.policy(self.ctrl)
        state=self.ctrl.load();active=state['active'];s.need(active in (None,request) and state['owner']=='v2')
        source,target,sr,tr,fp=current_pair(self.ctrl,p,grant,review=native)
        area=source['bundle']/'management';path=area/'reverse-drill.json'
        binding={'request':request,'controller':state['review'],'generation':state['generation'],
            'source':source['receipt']['native'],'target':target['receipt']['native'],'source_image':sr,'target_image':tr,
            'scope':s.sha(rb.stock.canonical(grant)),'source_compose':source['landed']['site']['compose_sha256']}
        prior=s.read(path,8192) if os.path.lexists(path) else None
        if prior is None or prior.get('binding')!=binding:
            # Prepare only while B still serves traffic and there has been NO rollback admission or previous effect.
            s.need(active is None and native is None and self.placements(None)==(sr['release'],source['folder'])
                   and request not in state['requests'],'no new rehearsal during an active rollback')
            d=drill(self.ctrl,p,sr,tr,source,target,request);prior={'binding':binding,'drill':d}
            # Fixed root-private, atomically superseded metadata only: no backup, DB or user file is replaced.
            r.store(path,prior);fs.sync_dir(area)
        d=prior['drill']; s.need(type(d['issued']) is int and 0<=int(self.ctrl.now())-d['issued']<=7200
            and all(samp['image']==slot['runtime_image_id'] and stockid(samp['container']) and
                    samp['http_health'] is True and samp['db_can_connect'] is True for samp,slot in [(d['before'],sr),(d['after'],tr)])
            and d['before']['container']!=d['after']['container'] and s.policy(self.ctrl)==grant and s.read(path,8192)==prior)
        q={'source':sr,'target':tr,'source_tree':source['source']['tree'],'target_tree':target['source']['tree'],
           'migration_fingerprint':fp,'schema':source['review']['proof']['schema'],'history_sha256':d['data']['history_sha256'],
           'current_compose_sha256':binding['source_compose'],'drill_sha256':s.sha(rb.stock.canonical(prior))}
        return q,s.sha(rb.stock.canonical(q))

    @_admission
    def recent_point(self,witness,source,target,request):
        grant=s.policy(self.ctrl);B,A,sr,tr,fp=current_pair(self.ctrl,self.prep,grant)
        prior=s.read(B['bundle']/'management'/'reverse-drill.json',8192)
        s.need(prior['binding']['request']==request and prior['drill']['data']==witness and (sr['release'],tr['release'])==(source,target))
        rid=B['receipt']['request'];row=self.ctrl.load()['requests'][rid]
        if int(self.ctrl.now())-row['issued']>7200: return super().recent_point(witness,source,target,request)
        s.need(0<=int(self.ctrl.now())-row['issued']<=7200)
        r=self.r;tool=r.maintenance_tool(source,Path(self.prep.__file__).absolute());meta=B['transaction']['backup'];folder=B['bundle']
        s.need(meta['source']['SQLite.db'][:2]==witness['db_inode']
               and rb.data._node(self.db().parent)==witness['volume_inode'] and (folder/'backup-manifest.json').is_file()
               and (folder/tool.MEDIA_DIRECTORY).is_dir() and tool.verify_final_backup(folder,meta)==folder/'final.db'
               and tool.digest_file(folder/'backup-manifest.json')==meta['media_manifest_sha256'])
        with closing(rb.data.b._db(folder/'final.db',sealed=True)) as conn:
            history,_=rb.data.b._inspect(conn)
        s.need([mid for mid,_ in history]==meta['history'] and rb.backup.digest(history)==witness['history_sha256'])
        return {'request':rid,'manifest_sha256':meta['media_manifest_sha256']}
