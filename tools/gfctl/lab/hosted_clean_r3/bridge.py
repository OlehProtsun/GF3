"""Isolated guest only. Do not claim a proxy container exists: assert the authentic private bridge GF3 trusts exists."""
import ipaddress,json,os,re,subprocess
from pathlib import Path
assert os.geteuid()==0 and not os.environ.get('GF3_DATA_ROLE') and Path.cwd()==Path('/root/gf3-oci-consumer') and os.uname().nodename=='gf3ev-clean-oci-r3-'+os.environ['GF3_TEST_NONCE'] and not Path('/opt/gf').exists()
assert os.readlink('/proc/self/ns/net') != os.environ['GF3_NETNS'] and Path('/var/lib/docker').is_dir()
v=lambda args:subprocess.check_output(args,timeout=40,encoding='utf-8').strip()
assert not v(['ip','-4','route','show','default']) and not v(['ip','-6','route','show','default'])
assert v(['docker','info','--format','{{.OSType}}/{{.Architecture}}']) in ('linux/amd64','linux/x86_64') and not v(['docker','ps','-aq']) and not v(['docker','image','ls','-q']) and not v(['docker','volume','ls','-q'])
assert not Path('/sys/class/net/br-gf3proxy').exists()
cidr='192.168.248.0/29';gw='192.168.248.1';ni=ipaddress.ip_network(cidr);assert ni.is_private and ni.prefixlen==29
for route in json.loads(v(['ip','-j','-4','route','show'])):
 dest=route.get('dst');assert not(dest and ipaddress.ip_network(dest,strict=False).overlaps(ni))
name='gf3-recovery-trusted-'+os.environ['GF3_TEST_NONCE'];uid=v(['docker','network','create','--driver','bridge','--internal','--ipv6=false','--subnet',cidr,'--gateway',gw,'--opt','com.docker.network.bridge.name=br-gf3proxy','--label','org.gf3.lab.role=recovery-private-trusted-proxy',name]);assert re.fullmatch('[a-f0-9]{64}',uid)
h=json.loads(v(['docker','network','inspect',uid]));assert len(h)==1;n=h[0]
assert n['Id']==uid and n['Name']==name and n['Driver']=='bridge' and n['Internal'] is True and not n.get('EnableIPv6') and not n.get('Containers') and n['Scope']=='local'
assert n['Options']['com.docker.network.bridge.name']=='br-gf3proxy' and n['Labels']=={'org.gf3.lab.role':'recovery-private-trusted-proxy'}
c=n['IPAM']['Config'];assert len(c)==1 and c[0]['Subnet']==cidr and c[0]['Gateway']==gw
a=json.loads(v(['ip','-j','-4','addr','show','dev','br-gf3proxy']));assert len(a)==1 and any(x['local']==gw and x['prefixlen']==ni.prefixlen for x in a[0]['addr_info'])
routes=json.loads(v(['ip','-j','-4','route','show']));assert any(x.get('dst')==cidr and x.get('dev')=='br-gf3proxy' for x in routes)
assert not v(['ip','-4','route','show','default']) and not v(['ip','-6','route','show','default'])
o=Path('/root/gf3-oci-consumer/authenticated-proxy-bridge.json');assert not o.exists();o.write_text(json.dumps({'cidr':cidr,'network_id':uid,'driver':'bridge','internal':True,'rfc1918_canonical':True,'OS_matched_gateway_and_prefix':True,'no_endpoints':True,'no_external_route':True}));o.chmod(0o600)
print('GF3_RESULT authentic-private-Docker-bridge trusted_cidr='+cidr+' network_id='+uid+' immutable_inspect=true OS_kernel_gateway_and_route=true internal=true no_containers=true no_external_route=true',flush=True)
