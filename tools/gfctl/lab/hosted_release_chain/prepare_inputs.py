"""Reacquire the exact original OCI bytes and independently witnessed public bundle; no signer or production credential."""
import os,subprocess,sys
from pathlib import Path
H=Path(__file__).resolve().parent;ROOT=H.parents[3]
sys.path[:0]=[str(H.parent/"hosted_clean_slots"),str(ROOT/"product/tools/gfctl"),str(ROOT/"product/tools/gfctl/lab")]
import authority as a
import kvm_release_media as selection
def main():
    top=Path("/home/runner/work/_temp")
    a.need(os.geteuid()!=0 and not Path("/opt/gf").exists() and os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and
           os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.environ.get("GITHUB_REF")=="refs/heads/codex/gf3-r4-lab-native-8d0bb09-1222"
           and Path(os.environ["RUNNER_TEMP"])==top,"only the isolated owner release matrix")
    a.need(a.run("git","-C",ROOT/"product","rev-parse","HEAD").decode().strip()==os.environ["GF3_NATIVE_TOOL_SOURCE"],
           "wrong separately reviewed operational tool")
    a.need(selection.REVIEWED_ARTIFACT is not None,"no completed native result selected")
    rid,rev,aid,sha,size=selection.REVIEWED_ARTIFACT
    run=a.api("actions/runs/"+str(rid));artifact=a.api("actions/artifacts/"+str(aid));jobs=a.api("actions/runs/"+str(rid)+"/attempts/1/jobs")["jobs"]
    a.need(run["head_sha"]==rev and run["head_branch"]=="codex/gf3-r4-lab-release-native-consumer" and
           run["repository"]["full_name"]==run["head_repository"]["full_name"]==a.OWNER and run["run_attempt"]==1 and run["status"]=="completed" and
           run["conclusion"]=="success" and run["event"]=="push" and run["path"]==".github/workflows/r4-lab-real-release-consumers.yml" and
           len(jobs)==2 and {q["name"] for q in jobs}=={"source-authority","five-serial-clean-machines"} and all(
             q["status"]=="completed" and q["conclusion"]=="success" and q["head_sha"]==rev for q in jobs),"not a completed independent source plus honest native controller")
    wr=artifact["workflow_run"];a.need(wr["id"]==rid and wr["head_sha"]==rev and wr["head_branch"]==run["head_branch"] and
            wr["head_repository_id"]==wr["repository_id"]==1086715477 and artifact["id"]==aid and artifact["size_in_bytes"]==size and
            artifact["digest"]=="sha256:"+sha and not artifact["expired"] and artifact["name"]==f"r4-genuine-five-native-consumers-{rid}-1",
            "wrong exact independently captured public evidence")
    d=top/"gf3-r4-release-input";d.mkdir(mode=0o700);a.download(aid,size,sha,d/"native.zip")
    a.acquire(top/"gf3-clean-subjects")
    print("Independently reacquired fixed original archives and completed physical proof; no keys, deploy or release approval.",flush=True)
if __name__=="__main__":os.umask(0o077);main()
