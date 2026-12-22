"""Checks for two actual restore points where only the first one was approved for the destination."""
import re

class SelectionDenied(Exception):
    """The fixed public CLI returned its published policy rejection, not an SSH or dependency error."""


def distinct_points(rehearsal, final, old_marker, new_marker):
    for k in ('backup','manifest','snapshot'):
        kind=r'gf-[a-f0-9]{32}' if k=='backup' else r'[a-f0-9]{64}'
        if not all(re.fullmatch(kind,str(p.get(k))) for p in (rehearsal,final)) or rehearsal[k]==final[k]:
            raise ValueError('rehearsal and cold point need distinct identities')
    if not all(re.fullmatch(r'[a-f0-9]{64}',str(x)) for x in (old_marker,new_marker)) or old_marker==new_marker:
        raise ValueError('source marker must change after the rehearsal')
    if any(rehearsal.get(k)!=final.get(k) for k in ('repository','image','release')) or not re.fullmatch(r'[a-f0-9]{64}',str(rehearsal.get('repository'))):
        raise ValueError('points must belong to the same independent repository and source image')
    import datetime
    def utc(p):
        t=datetime.datetime.fromisoformat(p['captured_at'])
        if t.utcoffset()!=datetime.timedelta(0):raise ValueError('expected UTC capture')
        return t
    if not utc(rehearsal)<utc(final) or any(p.get('backup_type')!='full-dr' for p in (rehearsal,final)):
        raise ValueError('points must be complete and ordered')


def decline_locked_selection(adapter, wrong, rid, plan, args):
    """Exercise the stock operator code. Refuse even a hypothetical submit at the harness boundary."""
    calls=[]
    class PlanOnly:
        def call(self,verb,**kwargs):
            calls.append((verb,kwargs.get('copy')))
            if calls!=[('plan',wrong)]:raise AssertionError('unapproved mutation or duplicate request')
            return adapter.call(verb,**kwargs)
    from gfctl.adapters.host_restore_peer import restore
    try:restore(PlanOnly(),rid,plan,args)
    except SelectionDenied:
        if calls==[('plan',wrong)]:return
    raise AssertionError('no exact installed-target plan refusal')


def policy_denial(result,rc):
    if (rc==3 and isinstance(result,dict) and type(result.get('code')) is int and result['code']==3
            and result.get('error')=='Request blocked by lab policy; inspect identity, state and role.'
            and 'operation_id' not in result and 'plan' not in result):
        raise SelectionDenied()
    raise AssertionError('not an explicit installed policy refusal')
