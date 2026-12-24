"""Fresh SSH PTYs and direct ledger/health readback; never use a Docker write from the test driver."""
import time
import qualification as q
import hosted_managed_lifecycle as app

KEY={"app-start":b"1","app-stop":b"2","app-restart":b"3"}

def exercise(arm,current,d,Pty,terminal_argv,checkpoint,refresh,ask,*,postboot=False):
    refresh();before=ask("status")
    q.need(before["owner"]=="v2" and before["active"] is None and before["boot"]==current["boot_id"]
           and before["workload"]["release"]==app.CLOSED and before["workload"]["https_db_ok"] is True,
           "expected-real-compatible-rollback-before-lifecycle")
    accepted={}
    chosen={'v2-lifecycle-restart':('app-restart',)} if postboot else app.RING
    for grant,actions in chosen.items():
        rid=arm(grant)
        session=None
        prefix="postboot-" if postboot else ""
        checkpoint(prefix+grant+"-armed",arm=rid,actions=list(actions),confirmation_sent=False)
        try:
            with Pty(terminal_argv(current,d)) as session:
                session.wait("LAB_V2_TERMINAL_LEASE_HELD","gfctl v2","Власник керування")
                for action in actions:
                    sub=app.sid(rid,action);verb=action[4:].upper();start=time.monotonic()
                    session.send(b"a")
                    session.wait("Контейнер зупинено." if action=="app-start" else "Контейнер працює.",
                                 "Вибір дії відкриває перевірку")
                    session.send(KEY[action])
                    session.wait("Запит: "+sub,"Введіть "+verb)
                    checkpoint(prefix+action+"-confirmation-boundary",request=sub,preview_observed=True,
                               confirmation_sent=False,completed=False)
                    session.send((verb+"\n").encode("ascii"))
                    checkpoint(prefix+action+"-confirmation-transmitted",request=sub,
                               confirmation_sent=True,completed=False)
                    session.wait(verb+": виконання підтверджено квитанцією.", "LAB_LIFECYCLE_ENTER_TO_CLOSE_"+action.upper(),limit=115)
                    session.send(b"\n")
                    session.wait("LAB_APP_CONFIRMED_"+action.upper())
                    accepted[action]={"request":sub,"seconds":round(time.monotonic()-start,3)}
                    checkpoint(prefix+action+"-terminal-acknowledged",request=sub,
                               terminal_acknowledged=True,independently_verified=False)
                session.send(b"q");session.ok()
        except Exception:
            # No SSH reconnect, status request or replay after a possibly admitted effect.
            try:
                diag=app.parse_failure(session.raw,rid,actions) if session is not None else None
                if diag is not None:checkpoint(prefix+grant+"-refusal",diagnostic=diag)
            except Exception:pass  # Never replace the original outcome.
            raise
        refresh();after=ask("status")
        q.need(after["owner"]=="v2" and after["boot"]==current["boot_id"] and after["generation"]==before["generation"]
               and after["entry_idle"] is True and after["active"] is None and after["workload"]==before["workload"]
               and after["workload"]["https_db_ok"] is True and after["stock_production_entry_denied"] is True
               and set(after["requests"])==set(before["requests"])|{v["request"] for v in accepted.values()}
               and all(after["requests"][k]==v for k,v in before["requests"].items()),
               "independent-lifecycle-application-or-ledger-readback-differs")
        for action in actions:
            details=accepted[action];row=after["requests"][details["request"]]
            q.need(row["action"]==action and row["status"]=="lifecycle-completed" and
                   row["generation"]==after["generation"] and row["boot"]==after["boot"] and
                   all(q.match(q.H64,row[k]) for k in ("target","approval","result_sha256","ingress_sha256")),
                   "no-durable-matching-LAB-lifecycle-control-receipt")
            details["result_sha256"]=row["result_sha256"]
            checkpoint(("postboot-" if postboot else "")+action+"-verified",request=details["request"],result_sha256=row["result_sha256"],
                       seconds=details["seconds"],release=app.CLOSED,data_sha256=after["workload"]["data_sha256"])
    return {"kind":"LAB_NATIVE_INSTALLED_APP_LIFECYCLE/1","actions":accepted,"verified_on":app.CLOSED,
            "postboot":postboot,"boot":current["boot_id"],"same_container":True,"protected_data_preserved":True,"production_authorized":False}
