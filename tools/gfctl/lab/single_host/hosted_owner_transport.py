"""LAB-only ordinary transport, one foreground SSH master per independently verified boot.

No production entry, effect replay, automatic reconnect or scheduler exception. The original
historical direct SSH callback is used only for the explicit one-shot reboot and boot/rescue
observations. Ordinary calls always traverse the pinned, already-running local ControlMaster.
"""
import subprocess
from pathlib import Path
import qualification as q
import hosted_reboot as reboot
import hosted_ssh_session_probe_transport as transport
from hosted_scope import require_owner_hosted


class OwnerEpoch:
    def __init__(self,d,initial,direct_ssh,direct_reboot_readback):
        expected=require_owner_hosted()/'gf3-r4-v1-qualification-kvm'
        q.need(d==expected and d.resolve(strict=True)==d and
               type(initial) is dict and initial.get('kind')=='gf3-ephemeral-qemu/1' and
               initial.get('accel')=='KVM' and initial.get('shared_mounts')==0 and
               initial.get('egress_denied') is True and initial.get('guest_address')=='192.0.2.15' and
               initial.get('port')==54911 and initial.get('qmp_path')==str(d/'qmp') and
               q.match(q.UUID,initial.get('vm_uuid')) and q.match(q.UUID,initial.get('boot_id')) and
               q.match(q.H32,initial.get('machine_id')) and q.match(r'ssh-ed25519 [A-Za-z0-9+/]{68}',initial.get('host_key')),
               'lab-owner-mux-wrong-isolated-host')
        self.dir=d;self.initial=dict(initial);self.proof=dict(initial)
        self.base=transport.pinned(d,initial['port'])
        q.need((d/'known_hosts').read_bytes()==('[127.0.0.1]:54911 '+initial['host_key']+'\n').encode('ascii'),
               'lab-owner-mux-unpinned-host-key')
        self.direct=direct_ssh;self.direct_reboot_readback=direct_reboot_readback
        self.master=None;self.phase='new';self.busy=False;self.seen=set()
        self.rescue=False;self.rescue_checks=0

    def _open(self,pf):
        boot=pf['boot_id']
        q.need(self.master is None and boot not in self.seen and self.phase in ('new','waiting'),
               'lab-owner-mux-reused-or-unplanned-boot')
        # Opening a new master is allowed only on these explicit entry/boot paths, never in command().
        self.phase='opening';self.seen.add(boot)
        master=transport.Master(self.base)
        try:
            master.__enter__()
        except BaseException:
            self.phase='failed';raise
        self.master=master
        try:
            # Even the original independent proof supplies a boot_id; read the actual kernel
            # through this exact transport before accepting any ordinary caller command.
            probe=master.command(reboot.GET_BOOT,limit=8,check=False)
            q.need(probe.returncode==0 and probe.stdout==(boot+'\n').encode('ascii') and not probe.stderr,
                   'lab-owner-mux-bound-boot-unverified')
        except BaseException:
            self.phase='failed';raise
        self.proof=dict(pf);self.phase='active'

    def __enter__(self):
        try:
            self._open(self.initial)
            return self
        except BaseException:
            self.__exit__(None,None,None);raise

    def _close(self):
        if self.master is not None:
            current,self.master=self.master,None
            current.__exit__(None,None,None)

    def __exit__(self,kind,value,tb):
        self.phase='closed';self._close()

    def command(self,command,limit=15,check=True,stdin=None):
        q.need(self.phase=='active' and not self.busy and self.master is not None and
               command!=reboot.REBOOT,'lab-owner-mux-ordinary-call-not-admitted')
        self.busy=True
        try:
            # Preserve exact caller rc/stdout for stock refusals, except loss of the SSH
            # transport is terminal even when a caller asked for check=False.
            r=self.master.command(command,limit=limit,check=check,stdin=stdin)
            q.need(r.returncode!=255,'lab-owner-mux-ordinary-transport-lost')
            return r
        except BaseException:
            self.phase='failed';raise
        finally:self.busy=False

    def reboot_once(self,expected,*,limit=20,rescue=False):
        q.need(self.phase=='active' and self.master is not None and not self.busy and
               expected==self.proof and type(rescue) is bool and type(limit) is int and
               limit==(15 if rescue else 20),'lab-owner-mux-unplanned-reboot')
        # The existing caller verifies owner/ledger and attests the same QMP VM first.
        # Only the idle own master is stopped, not any guest scope, service, or arbitrary process.
        self.phase='closing'
        try:
            self.master.alive()
            self._close()
        except BaseException:
            self.phase='failed';raise
        self.phase='pending';self.rescue=rescue;self.rescue_checks=0
        try:
            # Exactly one direct fixed reboot request. A lost acknowledgement permits only
            # actual boot readback, not a second dispatch.
            result=self.direct(reboot.REBOOT,limit=limit,check=False)
            q.need(result.returncode in (0,255),'lab-owner-mux-reboot-explicitly-refused')
            return result
        except subprocess.TimeoutExpired:
            raise
        except BaseException:
            self.phase='failed';raise

    def rescue_probe(self):
        # Actual pinned TCP negative, not failure to reach a closed or stale local mux.
        q.need(self.phase=='pending' and self.rescue and self.rescue_checks<2 and self.master is None,
               'lab-owner-mux-unplanned-rescue-probe')
        self.rescue_checks+=1
        try:
            r=self.direct(reboot.GET_BOOT,limit=9,check=False)
            q.need(r.returncode==255 and not r.stdout,'SSH-must-be-unavailable-in-rescue')
            return r
        except BaseException:
            self.phase='failed';raise

    def waitssh(self,old):
        q.need(self.phase=='pending' and self.master is None and old==self.proof['boot_id'] and
               (not self.rescue or self.rescue_checks==2),'lab-owner-mux-unplanned-boot-readback')
        self.phase='waiting'
        try:
            # This callback is the original pinned waitssh + original QMP/fields proof,
            # running with the historical direct SSH closure only within this transition.
            boot,pf=self.direct_reboot_readback(old)
            reboot.same_guest(self.proof,pf,boot)
            self._open(pf)
            return boot
        except BaseException:
            self.phase='failed';raise
