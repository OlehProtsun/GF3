"""Only the explicitly qualified legacy LF and enrolled CRLF assemblies, never arbitrary SQL normalization.

Isolated LAB comparator. Exact, distinct historical hashes remain immutable. Not a product verifier.
"""
import hashlib,json,subprocess
from xml.etree import ElementTree as ET
from pathlib import Path
RAW_LF="b125b152bb4f01e9253641035eaac19b9ff03d41f3767175216fdba9df94fe99"
ENROLLED="70cd29b707d4b2de76a94a18689b30fae1382dc9d47224b51462553117578688"
FIXTURE="636a7269df0ffab8e2b65f9053fd46eb1c92b62c"
TARGETS="a3d5aa57407c92f91d94c9c149333e1c382eeb2e"
MIGRATIONS="a9e55199cd6af8a3f0c021a7aa9deb6865433b1c"
BEFORE="1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
HISTORICAL="610ba19eab2b342cd24775ee5290d70e1a39be00"
DAL="7fdcce36fa9447dc4e4dbb3c0b35570b45ff5d86"
EXPECTED={
    "20260318143000_AddAvailabilityGroupMemberDisplayOrder":("operations.1.Sql",19),
    "20260318170000_AddScheduleEmployeeDisplayOrder":("operations.1.Sql",19),
    "20260404120000_AllowAvailabilityGroupDayNotes":("operations.0.Sql",39),
    "20260501090000_AddManagerManualShiftSwaps":("operations.0.Sql",69),
    "20260625200214_AddPersistentShiftSwapHistory":("operations.3.Sql",66),
    "20260716120000_ProtectBootstrapManager":("operations.1.Sql",7),
    "20260809120532_AddManagerGraphFillColorBinds":("operations.2.Sql",8),
    "20260819145856_AddScheduleVersionControl":("operations.6.Sql",77),
    "20261019193512_TrackAvailabilityNotificationEvents":("operations.5.Sql",1),
    "20261029193000_ReservePendingClaimOffer":("operations.0.Sql",8),
    "20261126170000_ExpandManagerNotepad":("operations.10.Sql",1),
    "20261218190000_AddScheduleModificationEvents":("operations.0.Sql",16),
}
def need(test,reason):
    if not test:raise ValueError("fixed EF contract: "+reason)
def h(x,ascii_only=True):
    return hashlib.sha256(json.dumps(x,ensure_ascii=ascii_only,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
def git(repo,*args):
    return subprocess.check_output(["git","-c","safe.directory="+str(repo),"-C",str(repo),*args],timeout=30)
def oid(repo,ref):return git(repo,"rev-parse","--verify",ref).decode("ascii").strip()
# The two PURE diagnostic functions below are byte-identical to their source in earlier
# reviewed Git blob bc39b79bf1df68585fb632009a89f2b5939dac25, run 50838116632.
def neq(a,b,loc=()):
    if isinstance(a,list) and isinstance(b,list) and len(a)==len(b):
        for i,(x,y) in enumerate(zip(a,b)):yield from neq(x,y,(*loc,str(i)))
    elif isinstance(a,dict) and isinstance(b,dict) and set(a)==set(b):
        for k in sorted(a):yield from neq(a[k],b[k],(*loc,k))
    elif a!=b:yield loc,a,b

def classify_sql(x,y):
    # Diagnostic only. Do not feed transformed strings back into the validator.
    if not isinstance(x,str) or not isinstance(y,str) or x.replace("\r\n","\n")!=y or x==y:return "not-solely-CRLF-to-LF"
    state="";i=0
    while i<len(x):
        c=x[i];n=x[i+1:i+2]
        if c=="\r" and n=="\n":
            if state not in ("","line"):return "CRLF-inside-quoted-or-block-text"
            if state=="line":state=""
            i+=2;continue
        if state=="line":
            if c=="\n":state=""
        elif state=="block":
            if c=="*" and n=="/":state="";i+=1
        elif state:
            if c==state:
                if n==state and state!="]":i+=1
                else:state=""
        elif c in ("'",'"',chr(96),"["):state="]" if c=="[" else c
        elif c=="-" and n=="-":state="line";i+=1
        elif c=="/" and n=="*":state="block";i+=1
        i+=1
    return "only-SQL-separator-CRLF" if state in ("","line") else "unclosed-SQL-token"

def compare(legacy,target,successor,repo,tool,target_rev):
    fingerprints=[h(x) for x in (legacy,target,successor)]
    need(fingerprints==[RAW_LF,ENROLLED,ENROLLED] and target==successor,"unexpected raw canonical source/target/successor SHA256")
    need(oid(repo,BEFORE+":DataAccessLayer")==oid(repo,HISTORICAL+":DataAccessLayer")==DAL,"legacy assembly input tree")
    need(oid(repo,BEFORE+":DataAccessLayer/Migrations")==oid(repo,target_rev+":DataAccessLayer/Migrations")==MIGRATIONS,"historical migration inputs")
    path="tools/gfctl/lab/fixtures/hero-history-v1.json";need(oid(tool,"HEAD:"+path)==FIXTURE,"original ninety-row enrollment changed")
    enrolled=json.loads(git(tool,"cat-file","blob",FIXTURE))
    ds=(legacy,target,successor)
    need(all(d["hasRuntimeSeed"] is False and {k:v for k,v in d.items() if k!="migrations"}==enrolled["metadata"] for d in ds),"provider/seed metadata")
    ids=[p[0] for p in enrolled["identities"]]
    need(len(ids)==len(set(ids))==90 and all([x["id"] for x in d["migrations"]]==ids for d in ds),"migration identity inventory/order")
    need([[r["id"],h(r,False)] for r in target["migrations"]]==enrolled["identities"],"not all ninety original row hashes")
    need(oid(repo,target_rev+":DataAccessLayer/Gf3LegacyMigrationSources.targets")==TARGETS,"closed legacy compiler pin set changed")
    xml=ET.fromstring(git(repo,"cat-file","blob",TARGETS))
    pins={e.attrib["Include"].removesuffix(".cs"):e.attrib["GitBytesSha256"] for e in xml.findall(".//_Gf3EnrolledSqlSource")}
    need(set(pins)==set(EXPECTED) and len(pins)==12,"unexpected pinned source")
    observed={}
    for x,y in zip(target["migrations"],legacy["migrations"],strict=True):
        diff=list(neq(x,y))
        if not diff:continue
        need(len(diff)==1 and x["id"] in EXPECTED,"unreviewed differing migration row or field count")
        where,crlf,lf=diff[0];field=".".join(where);k=x["id"];want,number=EXPECTED[k]
        need(field==want and classify_sql(crlf,lf)=="only-SQL-separator-CRLF" and crlf.count("\r\n")==number,"non-enrolled separator, quote, SQL command or field")
        src="DataAccessLayer/Migrations/"+k+".cs"; blob=git(repo,"cat-file","blob",BEFORE+":"+src)
        need(git(repo,"cat-file","blob",target_rev+":"+src)==blob and hashlib.sha256(blob).hexdigest()==pins[k],"actual source bytes differ")
        observed[k]={"field":field,"separators":number,"source_sha256":pins[k]}
    need(set(observed)==set(EXPECTED) and sum(r["separators"] for r in observed.values())==330,"incomplete historical difference proof")
    return {"kind":"gfctl-lab-historical-sql-portability/1","scope":"fresh Linux LF baseline vs enrolled target, not a byte claim for the historical production OCI",
            "legacy_raw":RAW_LF,"target_raw":ENROLLED,"successor_raw":ENROLLED,"raw_equal":False,"original_fixture":FIXTURE,
            "original_linux_artifact":17451826106,"original_linux_zip_sha256":"63982c6c6274ee15d59af09a887b76443d205bb0092e67bfe67ec4379ee6088b",
            "historical_proof":50838116632,"native_seed":False,"metadata":enrolled["metadata"],"identities":90,"exact_target_rows":90,
            "differing_fields":observed,"total_separators":330,"other_differences":0}
