"""Textual client; all model transitions are explicit, not side effects of rendering."""
from __future__ import annotations

import os
from textual.filter import NoColor

from rich.text import Text
from rich.table import Table
from gfctl import __version__
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

from .model import DemoAdapter, PAGES, SOURCES, STATES, Row, View, rows
from .installed_logs import QUERY_LIMIT

NAV={"dashboard":"Dashboard","server":"Server management","containers":"Containers","database":"Database",
     "deploy":"Deployments","backups":"Backups","rollback":"Rollback","logs":"Live logs","monitor":"Monitoring",
     "diagnostics":"Diagnostics","maintenance":"Maintenance","history":"History","settings":"Settings"}

CSS = """
Screen { background: #10191f; color: #d7e4e6; }
#mast { height: 2; background: #1c3038; color: #c6e8df; padding: 0 1; content-align: left middle; }
#layout { height: 1fr; }
#nav { width: 23; height: 1fr; padding: 1 0; background: #15252c; border: none; }
#nav > .option-list--option, #data > .option-list--option { padding: 0 1; }
OptionList > .option-list--option-highlighted { background: #314751; color: white; }
OptionList:focus > .option-list--option-highlighted { background: #28564e; color: #ffffff; }
#center { width: 1fr; padding: 1 1 0 1; }
#kicker { height: 1; color: #8bd1bd; text-style: bold; }
#heading { height: 1; text-style: bold; color: #edf6f6; }
#sub { height: auto; max-height: 2; color: #a4b7bf; margin: 0 0 1 0; }
#data { height: 1fr; border: none; padding: 0; background: #10191f; scrollbar-size: 1 1; }
#aside { width: 29; padding: 1 1; background: #192830; }
#aside_title { color: #8bd1bd; text-style: bold; height: 2; }
#detail { height: auto; }
.ascii-mode Input { border: ascii #79949a; }
.ascii-mode OptionList, .ascii-mode VerticalScroll { scrollbar-size: 0 0; }
.no-colors OptionList:focus > .option-list--option-highlighted, .no-colors Button:focus { text-style: bold reverse; }
.no-colors #apply:disabled { text-style: dim; }
#note { height: auto; max-height: 4; color: #c5d8d8; margin: 1 0 0 0; }
#search, #phrase { height: 3; margin: 0; }
#actionbar { height: 3; align-horizontal: left; }
Button { min-width: 10; height: 3; margin: 0 1 0 0; border: none; }
#apply:disabled { color: #a4b5ba; background: #29373b; }
#feedback { height: auto; max-height: 2; color: #eabe7f; padding: 0 1; }
#shortcuts { width: 1fr; height: 1; }
#job_badge { width: 28; height: 1; text-align: right; text-style: bold; }
.compact.nav-hidden #nav { display: none; }
#keys { height: 1; background: #203239; color: #c5e0dc; padding: 0 1; }
.compact #aside { display: none; }
#back_panel { display: none; }
.detail-mode #aside { display: none; }
.compact.detail-mode #back_panel { display: block; }
.compact #nav { width: 17; padding: 0; }
.compact #center { padding: 0 1; }
.expanded #nav, .expanded #aside { display: none; }
.compact.detail-mode #aside { display: block; width: 1fr; }
.compact.detail-mode #center { display: none; }
Help { align: center middle; background: #000000 60%; }
#help_box { width: 64; max-width: 95%; height: auto; max-height: 90%; background: #21323a; padding: 1 2; }
#help_box Static { height: auto; }
"""

class Help(ModalScreen):
    BINDINGS = [("escape","dismiss","Back"),("question_mark","dismiss","Back")]
    def compose(self):
        with VerticalScroll(id="help_box"):
            yield Static("GFCTL / SHORTCUTS\n\nArrow keys  Select a row; Enter opens details or prepares a plan.\n"
                         "Tab / Shift+Tab  Move focus. N focuses navigation.\n"
                         "R  Refresh. / search logs. C cycle log source. W time range.\n"
                         "Space  Pause/follow observations. The underlying job continues.\n"
                         "X  Expand panel. I  Show detail at compact width.\n"
                         "P  Prepare an allowed DEMO plan; never apply by shortcut.\n"
                         "T  Detach/attach. H  Browse history. L  Container logs. M  Monitoring.\n"
                         "B  Post-reboot checks. G  Guard (installed service only).\n"
                         "F  Inject a DEMO failure for an active simulated job.\n"
                         "Q  Close this observer. Esc  Back/cancel.", markup=False)
            yield Button("Back",id="help_back")

    @on(Button.Pressed, "#help_back")
    def close_help(self):
        self.dismiss()


class GFConsole(App):
    TITLE = "GFCTL"
    CSS = CSS
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("q","quit","Quit"), Binding("escape","back","Back"),
        Binding("question_mark","help","Help"), Binding("r","read_now","Refresh"),
        Binding("slash","search","Search"), Binding("space","pause","Pause/follow"),
        Binding("x","expand","Expand"), Binding("n","navigation","Navigate"),
        Binding("i","detail","Details"), Binding("p","plan","Prepare"),
        Binding("t","attach","Attach"), Binding("f","fault","Demo failure"),
        Binding("l","logs","Logs"), Binding("h","history","History"), Binding("m","monitor","Monitoring"),
        Binding("b","postboot","Post-reboot checks"), Binding("g","guard","Guard"),
        Binding("s","storage","Storage"), Binding("u","storage_cancel_job","Stop cleanup"),
        Binding("c","source","Source"), Binding("w","window","Time range"),
    ]

    def __init__(self, adapter, *, start="dashboard", ticking=True, ascii_mode=None):
        super().__init__()
        self.adapter=adapter
        self.demo=isinstance(adapter,DemoAdapter)
        self.fixture=getattr(adapter,"fixture_only",False)
        self.installed=getattr(adapter,"installed_console",False)
        self.operations_client=self.fixture or self.installed
        self.can_submit=self.demo or self.operations_client
        self._service_busy=False
        live_pages={"postboot":"Post-reboot checks","guard":"Guard","storage":"Storage"} if self.installed else {}
        self.pages=PAGES|live_pages
        self.nav={}
        for name,label in NAV.items():
            self.nav[name]=label
            if name=="dashboard" and self.installed:self.nav["postboot"]=live_pages["postboot"]
            if name=="monitor" and self.installed:
                self.nav["guard"]=live_pages["guard"]
                self.nav["storage"]=live_pages["storage"]
        self.page=start if start in self.pages else "dashboard"
        self.ticking=ticking
        self.ascii_mode=(os.getenv("TERM")=="dumb" or os.getenv("GFCTL_ASCII")=="1") if ascii_mode is None else ascii_mode
        self.monochrome = self.no_color
        if self.no_color:
            self._filters.append(NoColor())
        self.mouse_enabled=os.getenv("GFCTL_MOUSE","1")!="0"
        self.poll_choices=(1,2,5) if self.demo else (2,5,10)
        self.interval, self.clock, self.local = self.poll_choices[0], 0, False
        self.paused=False
        self.log_source="All"
        self.query=""
        self.window=0
        self.show_details=False
        self.expanded=False
        self.anchors={}
        self.last_rows: list[Row]=[]
        self.view=View("",(),"")
        self.flash=""
        self.previous="dashboard"
        self._mounted_ui=False
        self._user_monochrome=None
        self._visible_state=None
        self._mast_text=None
        self._frozen_view=None
        self._last_compact=None
        self._source_of_plan="deploy"

    async def on_event(self, event):
        if isinstance(event,events.MouseEvent) and not self.mouse_enabled:
            return
        await super().on_event(event)

    def compose(self) -> ComposeResult:
        yield Static("",id="mast",markup=False)
        with Horizontal(id="layout"):
            yield OptionList(*(Option(Text(label),id=k) for k,label in self.nav.items()),id="nav",markup=False)
            with Vertical(id="center"):
                yield Static("",id="kicker",markup=False)
                yield Static("",id="heading",markup=False)
                yield Static("",id="sub",markup=False)
                yield OptionList(id="data",markup=False)
                yield Static("",id="note",markup=False)
                yield Input(placeholder="Filter retained log entries",id="search",max_length=QUERY_LIMIT if self.installed else 0)
                yield Input(placeholder="Type the exact confirmation shown above",id="phrase")
                with Horizontal(id="actionbar"):
                    yield Button("Cancel",id="cancel")
                    yield Button("Apply demo",id="apply")
                    yield Button("Prepare plan",id="primary")
                    yield Button("Details",id="secondary")
            with VerticalScroll(id="aside",can_focus=False):
                yield Static("INSPECTOR",id="aside_title",markup=False)
                yield Static("",id="detail",markup=False)
                yield Button("Back to panel", id="back_panel")
        yield Static("",id="feedback",markup=False)
        with Horizontal(id="keys"):
            yield Static("",id="shortcuts",markup=False)
            yield Static("",id="job_badge",markup=False)

    def on_mount(self):
        self._mounted_ui=True
        if self.installed:
            self._installed_task(self.adapter.refresh,lambda _:None)
        elif not self.demo:
            self.adapter.refresh()
        self.screen.set_class(bool(self.ascii_mode),"ascii-mode")
        self.screen.set_class(bool(self.monochrome),"no-colors")
        self.set_layout(self.size.width)
        self.activate(self.page,initial=True)
        if self.ticking:
            self.set_interval(1,self.pulse)

    def on_resize(self,event):
        if self._mounted_ui:
            self.set_layout(event.size.width)

    def set_layout(self,width):
        compact=width<104
        self.screen.set_class(compact,"compact")
        if compact!=self._last_compact:
            self._last_compact=compact
            labels={"server":"Server", "deploy":"Deployments","progress":"Deploy progress",
                    "backups":"Backups","rollback":"Rollback","history":"History","postboot":"Post-reboot"}
            nav=self.query_one("#nav",OptionList)
            for key, title in self.nav.items():
                nav.replace_option_prompt(key,Text(labels.get(key,title) if compact else title,no_wrap=True))

    def check_action(self, action, parameters):
        if action in ("postboot","guard","storage","storage_cancel_job") and not self.installed:return False
        if isinstance(self.focused,Input) and action not in ("back","quit") and action in {
              "read_now","expand","pause","help","search","plan","attach","fault","logs","history","monitor","postboot","guard","storage","storage_cancel_job","source","window","navigation","detail"}:
            return False
        if isinstance(self.focused,Input) and action=="quit":
            return False
        return True

    def msg(self,value):
        self.flash=value
        if self._mounted_ui:
            self.query_one("#feedback",Static).update(value)
            self.query_one("#feedback").display=bool(value)

    def activate(self,page,initial=False):
        if page not in self.pages:
            return
        table=self.query_one("#data",OptionList)
        if not initial:
            self.anchors[self.page]=(table.highlighted_option.id if table.highlighted_option else None, table.scroll_y)
            self.previous=self.page
        self.page=page
        if self.operations_client:
            self.adapter.select(page)
        self.show_details=False
        self.screen.remove_class("detail-mode")
        self._frozen_view=None
        self.msg("")
        self.query_one("#phrase",Input).value=""
        self.query_one("#search",Input).display=False
        nav=self.query_one("#nav",OptionList)
        navpage=page if page in self.nav else self._source_of_plan if page=="confirm" else "deploy" if page=="progress" else "history"
        nav.highlighted=nav.get_option_index(navpage)
        self.redraw(new_page=True)
        if page=="confirm":
            # Make the complete immutable identity visible in the wide inspector
            # while Cancel (never the table or Apply) retains keyboard focus.
            for index,row in enumerate(self.view.rows):
                if row.key in ("artifact","identity"):
                    table.highlighted=index
                    break
            self.query_one("#cancel",Button).focus()
        elif table.option_count:
            table.focus()
        else:
            nav.focus()

    def settings(self):
        entries=rows(("profile","Profile",f"{self.adapter.env} / {self.adapter.host}","Fixed to the selected source. No network host discovery."),
              ("interval","Refresh interval",f"{self.interval} s",
               "Enter cycles 1, 2 and 5 seconds." if self.demo else
               "Enter cycles 2, 5 and 10 seconds for this viewer only; shared collection is unchanged."),
              ("zone","Clock","UTC+01:00 (fixed)" if self.local else "UTC","Enter switches display; stored timestamps remain UTC."),
              ("ascii","ASCII graph symbols",str(bool(self.ascii_mode)),"Enter changes graph glyphs."),
              ("color","Color","Monochrome" if self.monochrome else "Color","NO_COLOR always wins."),
              ("mouse","Mouse","On" if self.mouse_enabled else "Off","Keyboard remains available."),
              ("policy","Host policy","Service-enforced" if self.installed else "Read-only","Every installed action requires a server-issued plan." if self.installed else "No host settings are modified."))
        if self.demo:
            entries+=rows(("scenario","Demo data state",self.adapter.state,"Enter cycles Fresh, Loading, Empty, Unknown, Partial, Stale, Disconnected, Denied, Busy and Recovery required."))
        return View("Client-only preferences / Enter previews local changes",entries,
                    "Settings affect this observer only. No configuration or host policy is saved.")

    def _installed_task(self,func,after):
        if self._service_busy: return
        self._service_busy=True
        async def run():
            import asyncio
            try:
                result=await asyncio.to_thread(func)
            except Exception:
                self.msg("Installed service unavailable. No automatic retry of any change.")
            else:
                after(result)
            finally:
                self._service_busy=False
                self.redraw()
        self.run_worker(run(),group="installed-service",exit_on_error=False)

    def pulse(self):
        self.clock+=1
        if self.demo:
            self.adapter.tick(1)
        cadence=self.interval if self.demo else max(self.interval,2)
        if self.clock%cadence==0:
            if not self.demo:
                if self.paused and self.page in ("logs","monitor"):
                    return
                if self.installed:
                    self._installed_task(self.adapter.refresh,lambda _:None)
                    return
                self.adapter.refresh()
            self.redraw()

    def redraw(self,new_page=False):
        if not self._mounted_ui:
            return
        paused=self.paused and self.page in ("logs","monitor")
        if paused and self._frozen_view is not None:
            v=self._frozen_view
        else:
            v=(self.settings() if self.page=="settings" else self.adapter.page(
                self.page,ascii_mode=self.ascii_mode,log_source=self.log_source,query=self.query,window=self.window))
            self._frozen_view=v if paused else None
        self.view=v
        host=self.adapter.host
        short=host if len(host)<=22 else host[:12]+"..."+host[-7:]
        if self.demo:
            info=f"{self.adapter.scenario}  |  age {self.adapter.now-self.adapter.observed}s"
        else:
            info="age "+self.adapter.observation_age()
        mast=f"GFCTL {__version__}  |  {self.adapter.mode} / {short}  |  {self.adapter.stamp(local=self.local)}  |  {info}  |  {self.adapter.state}"
        if self._mast_text!=mast:
            self.query_one("#mast",Static).update(mast)
            self._mast_text=mast
        job=self.adapter.job
        confirm=self.page=="confirm"
        enabled=bool(confirm and self.can_submit and not self.adapter.reason(self.query_one("#phrase",Input).value))
        signature=(self.page,v,self.ascii_mode,self.monochrome,self.paused,self.show_details,self.size.width<104,
                   None if not job else (job.key,job.phase),bool(self.adapter.plan),enabled)
        # Input events may change the button between snapshots. Reconcile this guard
        # even if the cached rows and computed availability match a previous frame.
        guard=self.query_one("#apply",Button)
        if guard.disabled==enabled:
            guard.disabled=not enabled
        if not new_page and signature==self._visible_state:
            return
        self._visible_state=signature
        self.query_one("#kicker",Static).update(f"{list(self.pages).index(self.page)+1:02d} / OPERATIONS")
        self.query_one("#heading",Static).update(self.pages[self.page])
        self.query_one("#sub",Static).update(("PAUSED  |  " if paused else "")+v.subtitle)
        self.query_one("#note",Static).update(v.note)
        self.sync_rows(list(v.rows),new_page)
        confirm=self.page=="confirm"
        for ident in ("cancel","apply"):
            self.query_one("#"+ident).display=confirm
        self.query_one("#phrase").display=bool(confirm and self.can_submit and self.adapter.plan)
        apply=self.query_one("#apply",Button)
        apply.label="Apply demo" if self.demo else "Apply to lab"
        apply.disabled=not enabled
        primary=self.query_one("#primary",Button)
        alt=self.query_one("#secondary",Button)
        label={"deploy":"Prepare plan", "server":"Review action", "containers":"Plan restart","backups":"Restore plan",
               "progress":"Attach / detach","logs":"Source","monitor":"Time range","history":"View operation",
               "settings":"Change setting","storage":"Select / review"}.get(self.page)
        primary.display=bool(label) and not confirm
        if label:
            primary.label="Recheck evidence" if self.installed and self.page=="progress" and self.adapter.recovery_release() else label
        if self.page in ("deploy","server","containers","backups","progress","history"):
            primary.disabled=not (self.demo or (self.operations_client and self.page in ("server","progress","history")) or (self.installed and self.page in ("backups","deploy")))
        else:
            primary.disabled=False
        if self.installed and self.page in ("server","backups","deploy"):
            selected=self.selected()
            primary.disabled=not (selected and self.adapter.can_plan(selected.key))
        if self.installed and self.page=="storage":
            selected=self.selected()
            primary.disabled=not bool(selected and self.adapter.storage_key_available(selected.key))
        alt.display=not confirm
        inspector_visible=(self.show_details if self.size.width<104 else not self.show_details)
        alt.label="Hide details" if inspector_visible else "Show details"
        self.update_detail()
        job=self.adapter.job
        if job:
            phase=self.adapter.phase_names(job)[job.phase]
            badge=f"{job.key} / "+{"WRITES_MAY_RESUME":"write marker","private_healthy":"private health"}.get(phase,phase)
        else:
            badge="No running job" if self.demo else ("Fixture only" if self.fixture else "Installed LAB" if self.installed else "Read-only")
        hint={"logs":" / Search  C Source  Space Pause","monitor":" W Range  Space Pause",
              "progress":" T Attach/detach","confirm":" Esc Cancel","settings":" Enter Change",
              "server":" Enter Inspect","containers":" L Logs","deploy":" P Plan","backups":" Enter Inspect",
              "storage":" Enter Select  I Details"}.get(self.page," I Details")
        keys="N Menu  |  M Monitor  |" if not self.installed else "N Menu  |  S Storage  |"
        if self.installed and self.page in {"dashboard","postboot","guard"}:
            hint=" B Post-reboot  G Guard"
        self.query_one("#shortcuts",Static).update(Text(keys+hint+"  |  ? Help  |  Q Quit",no_wrap=True,overflow="crop"))
        self.query_one("#job_badge",Static).update(Text(badge,no_wrap=True,overflow="crop"))

    def row_prompt(self,row):
        # Give each cell its own wrapping boundary; a long value never spills into its label.
        prompt=Table.grid(expand=True,padding=(0,1))
        prompt.add_column(width=17 if self.size.width<104 else 21,overflow="fold")
        prompt.add_column(ratio=1,overflow="fold")
        value=row.value
        if self.page=="failure" and row.key=="phase" and value!="Unknown":
            style="bold" if self.monochrome else "bold #ffb79b"
        elif self.page=="failure" and row.key in ("last","intent"):
            style=None  # The name of a health phase is not an observed healthy status.
        elif any(s in value.upper() for s in ("FAILED","BLOCKED","ERROR","DENIED")):
            style="bold" if self.monochrome else "bold #ffb79b"
        elif any(s in value.upper() for s in ("VERIFIED","HEALTHY","DONE","SUCCEEDED","PASS")):
            style="bold" if self.monochrome else "#91e1be"
        else:
            style=None
        prompt.add_row(Text(row.caption,style=None if self.monochrome else "#a4c4c8",overflow="fold"),
                       Text(value,style=style,overflow="fold"))
        return prompt

    def sync_rows(self,new,new_page):
        if not new_page and new==self.last_rows:
            return
        data=self.query_one("#data",OptionList)
        oldkeys=[r.key for r in self.last_rows]
        keys=[r.key for r in new]
        sel,scroll=(self.anchors.get(self.page,(None,0)) if new_page else
                    (data.highlighted_option.id if data.highlighted_option else None,data.scroll_y))
        # Fixed-ID updates avoid remounting widgets, resetting focus or moving an inspector.
        if new_page or oldkeys!=keys:
            append_only=not new_page and keys[:len(oldkeys)]==oldkeys
            if append_only:
                data.add_options([Option(self.row_prompt(r),id=r.key) for r in new[len(oldkeys):]])
            else:
                data.set_options([Option(self.row_prompt(r),id=r.key) for r in new])
            if sel in keys:
                data.highlighted=keys.index(sel)
            elif keys:
                data.highlighted=0
            if self.page=="logs" and not self.paused and keys and (
                    (new_page and self.page not in self.anchors) or (append_only and (not oldkeys or sel==oldkeys[-1]))):
                data.highlighted=len(keys)-1
                data.scroll_end(animate=False)
            else:
                if not new_page and oldkeys and int(scroll)<len(oldkeys) and oldkeys[int(scroll)] in keys:
                    scroll=keys.index(oldkeys[int(scroll)])
                data.scroll_to(y=scroll,animate=False,immediate=True)
        else:
            for a,b in zip(self.last_rows,new):
                if a!=b:
                    data.replace_option_prompt(b.key,self.row_prompt(b))
        self.last_rows=new

    def selected(self):
        opt=self.query_one("#data",OptionList).highlighted_option
        return next((r for r in self.last_rows if opt and r.key==opt.id),None)

    def update_detail(self):
        row=self.selected()
        self.query_one("#detail",Static).update(
            (row.caption+"\n\n"+row.value+"\n\n"+(row.detail or f"Evidence: {row.key} / source: {self.adapter.host}")) if row else "No selected record.")

    @on(OptionList.OptionHighlighted,"#data")
    def select_detail(self):
        self.update_detail()
        if self.installed and self.page in ("server","backups","deploy") and self._mounted_ui:
            selected=self.selected()
            self.query_one("#primary",Button).disabled=not (selected and self.adapter.can_plan(selected.key))

        if self.installed and self.page=="storage" and self._mounted_ui:
            selected=self.selected()
            self.query_one("#primary",Button).disabled=not bool(selected and self.adapter.storage_key_available(selected.key))

    @on(OptionList.OptionSelected,"#nav")
    def change_page(self,event):
        self.activate(event.option.id)

    @on(OptionList.OptionSelected,"#data")
    def choose_row(self,event):
        if self.page in ("server","containers","backups") or (self.installed and self.page=="deploy"):
            self.action_plan()
        elif self.installed and self.page=="storage":
            self.storage_select(event.option.id)
        elif self.page=="settings":
            self.pref()
        elif self.page=="history" and self.can_submit:
            self.inspect_history(event.option.id)
        else:
            self.action_detail()

    @on(Input.Changed,"#search")
    def filter_rows(self,event):
        self.query=event.value
        self._frozen_view=None
        if self._mounted_ui and self.page=="logs":
            self.redraw()

    @on(Input.Changed,"#phrase")
    def validate_phrase(self,event):
        if self._mounted_ui and self.page=="confirm":
            self.query_one("#apply",Button).disabled=not self.can_submit or bool(self.adapter.reason(event.value))

    @on(Input.Submitted,"#phrase")
    def enter_phrase(self):
        if not self.query_one("#apply",Button).disabled:
            self.query_one("#apply",Button).focus()
        else:
            self.msg(self.adapter.reason(self.query_one("#phrase",Input).value) if self.can_submit else "Read-only")

    @on(Button.Pressed)
    def clicked(self,event):
        key=event.button.id
        if key=="cancel":
            if self.can_submit:
                self.adapter.plan=None
            self.activate(self._source_of_plan)
        elif key=="apply":
            if self.can_submit and self.page=="confirm":
                phrase=self.query_one("#phrase",Input).value
                if self.installed:
                    if self._service_busy:
                        self.msg("A service request is already in progress. No second submission was sent.")
                        return
                    prior=self.adapter.last_request
                    def submitted(job):
                        request=self.adapter.last_request
                        if job or (request and request!=prior and self.adapter.attached==request):
                            # Missing acknowledgment is not failure or permission to replay.
                            # Show the exact pending request through the existing read-only poll.
                            self.activate("progress")
                        if not job:self.msg(self.adapter.error)
                    self._installed_task(lambda:self.adapter.apply(phrase),submitted)
                    return
                j=self.adapter.apply(phrase)
                if j:
                    self.activate("progress")
                elif self.operations_client:
                    self.redraw()
                    self.msg(self.adapter.error)
        elif key in ("secondary","back_panel"):
            self.action_detail()
        elif key=="primary":
            if self.page in ("server","containers","deploy","backups"):
                self.action_plan()
            elif self.installed and self.page=="storage" and self.selected():
                self.storage_select(self.selected().key)
            elif self.page=="progress":
                if self.installed and self.adapter.recovery_release():
                    self._installed_task(self.adapter.recheck,lambda _:None)
                else:self.action_attach()
            elif self.page=="logs":
                self.action_source()
            elif self.page=="monitor":
                self.action_window()
            elif self.page=="settings":
                self.pref()
            elif self.page=="history" and self.can_submit and self.selected():
                self.inspect_history(self.selected().key)

    def inspect_history(self,key):
        if self.demo:
            j=next((x for x in self.adapter.jobs if x.key==key),None)
            if j is None:
                self.show_details=self.size.width<104
                self.screen.set_class(self.show_details,"detail-mode")
                self.update_detail()
                self.redraw()
                return
            self.adapter.selected_job=self.adapter.attached=key
            self.activate({"Succeeded":"success","Failed":"failure"}.get(j.outcome,"progress"))
        else:
            if self.installed and self._service_busy:
                self.msg("Reading the installed service. Choose the exact operation once it finishes.")
                return
            head=next((entry for entry in self.adapter.records if entry.get("operation_id")==key),{})
            if self.installed:
                if not head or not self.adapter.attach_exact(key):
                    self.msg(self.adapter.error or "Select an exact operation in History.")
                    return
            else:self.adapter.attached=key
            self.activate("failure" if head.get("phase") in ("recovery","failed-no-effect") else "progress")

    def pref(self):
        row=self.selected()
        if not row:
            return
        key=row.key
        if key=="interval":
            choices=self.poll_choices
            self.interval=choices[(choices.index(self.interval)+1)%len(choices)]
        elif key=="zone":
            self.local=not self.local
        elif key=="ascii":
            self.ascii_mode=not self.ascii_mode
            self.screen.set_class(bool(self.ascii_mode),"ascii-mode")
        elif key=="mouse":
            self.mouse_enabled=not self.mouse_enabled
        elif key=="color" and not self.no_color:
            self.monochrome=not self.monochrome
            if self.monochrome:
                self._user_monochrome=NoColor()
                self._filters.append(self._user_monochrome)
            elif self._user_monochrome in self._filters:
                self._filters.remove(self._user_monochrome)
            self.screen.set_class(bool(self.monochrome),"no-colors")
            self.refresh(layout=True)
        elif key=="scenario" and self.demo:
            if self.adapter.recovery_job:
                self.msg("Recovery required in this simulation. Restart the demo for a new scenario.")
                return
            self.adapter.state=STATES[(STATES.index(self.adapter.state)+1)%len(STATES)]
        else:
            self.msg("Fixed for this observer; no host configuration changed.")
            return
        self.redraw()
        self.msg("Client preference changed for this session.")

    def action_plan(self):
        if self.operations_client:
            row=self.selected()
            if self.installed and row:
                if self._service_busy:
                    self.msg("Reading the installed service; retry once its current request finishes.")
                    return
                origin=self.page
                def then(p):
                    if p and self.page==origin:
                        self._source_of_plan=origin; self.activate("confirm")
                    elif not p:self.msg(self.adapter.error)
                self._installed_task(lambda:self.adapter.request_plan(row.key),then)
                return
            if (self.page=="server" or (self.installed and self.page in ("backups","deploy"))) and row and self.adapter.request_plan(row.key):
                self._source_of_plan=self.page
                self.activate("confirm")
            else:
                self.msg(self.adapter.error or "No qualified operation for this selection.")
            return
        if not self.demo:
            self.msg("Read-only laboratory observer. No request submitted.")
            return
        key=self.selected().key if self.selected() else None
        verb,target={"deploy":("deploy",None),"server":("stop-app",None),"containers":("restart",key),
                     "backups":("restore","backup-"+(key or ""))}.get(self.page,(None,None))
        if not verb or (self.page=="server" and key!="app") or (self.page=="backups" and not any(p.key==key and p.full and p.kind=="routine full" for p in self.adapter.ledger.points)):
            self.msg("Blocked: no eligible plan for that selection.")
            return
        if self.adapter.request_plan(verb,target):
            self._source_of_plan=self.page
            self.activate("confirm")
        else:
            self.msg("Plan blocked: check job, source state and active target.")

    def action_attach(self):
        if self.page!="progress" and self.demo and self.adapter.job:
            self.adapter.attached=self.adapter.job.key
            self.activate("progress")
            return
        if self.operations_client and self.page=="progress":
            if self.installed:
                if self._service_busy:
                    self.msg("Reading the installed service. Reattach once its current request finishes.")
                    return
                if not self.adapter.toggle_attachment():
                    self.msg(self.adapter.error)
                    return
                self.msg("")
                self._installed_task(self.adapter.refresh,lambda _:None)
            else:
                self.adapter.attached=(None if self.adapter.attached else
                    (self.adapter.records[-1]["operation_id"] if self.adapter.records else None))
                self.adapter.refresh()
            self.redraw()
            return
        if not self.demo or self.page!="progress":
            return
        if self.adapter.attached:
            self.adapter.attached=None
        elif self.adapter.job:
            self.adapter.attached=self.adapter.job.key
        self.redraw()

    def action_fault(self):
        if self.demo and self.page=="progress" and self.adapter.job:
            self.adapter.job.fail_next=True
            self.msg("DEMO fault scheduled for the next simulated phase boundary.")

    def action_search(self):
        if self.page!="logs":
            self.activate("logs")
        box=self.query_one("#search",Input)
        box.display=True
        box.focus()

    def action_read_now(self):
        if self.installed:
            self._installed_task(self.adapter.refresh,lambda _:self.msg("Installed snapshot refreshed."))
            return
        if self.demo:
            if self.adapter.state=="Disconnected":
                self.adapter.state="Fresh"
                self.adapter.observed=self.adapter.now
        elif self.operations_client and self.page in ("failure","progress","rollback","deploy","history","logs"):
            self.adapter.select(self.page)
        else:
            self.adapter.refresh()
        self.redraw()
        self.msg("Snapshot refreshed. No operation was started.")

    def action_pause(self):
        if self.page not in ("logs","monitor"):
            return
        self.paused=not self.paused
        self._frozen_view=self.view if self.paused else None
        self.redraw()
        if self.page=="logs" and not self.paused:
            table=self.query_one("#data",OptionList)
            if table.option_count:
                table.highlighted=table.option_count-1
                table.scroll_end(animate=False)

    def action_expand(self):
        self.expanded=not self.expanded
        self.screen.set_class(self.expanded,"expanded")

    def action_navigation(self):
        self.expanded=False
        self.screen.remove_class("expanded")
        nav=self.query_one("#nav",OptionList)
        if self.size.width<104 and self.focused is nav and not self.screen.has_class("nav-hidden"):
            self.screen.add_class("nav-hidden")
            self.query_one("#data").focus()
        else:
            self.screen.remove_class("nav-hidden")
            nav.focus()

    def action_detail(self):
        self.show_details=not self.show_details
        self.screen.set_class(self.show_details,"detail-mode")
        if self.size.width>=104:
            self.query_one("#aside",VerticalScroll).scroll_home(animate=False)
        self.redraw()

    def action_source(self):
        if self.page=="logs":
            self.log_source=SOURCES[(SOURCES.index(self.log_source)+1)%len(SOURCES)]
            self._frozen_view=None
            self.redraw()

    def action_window(self):
        if self.page=="monitor":
            self.window=(self.window+1)%3
            self._frozen_view=None
            self.redraw()

    def action_monitor(self):
        self.activate("monitor")

    def action_postboot(self):
        if self.installed:self.activate("postboot")

    def action_guard(self):
        if self.installed:self.activate("guard")

    def action_storage(self):
        if self.installed:self.activate("storage")

    def storage_select(self,key):
        if key=="cleanup-selected":
            if self.adapter.can_plan(key):
                self.action_plan()
            else:
                self.msg("Choose proven objects from a finished Storage analysis first.")
            return
        if key not in {"scan-start","scan-cancel","storage-sort","storage-mode","storage-select"} and not key.startswith(("object:","storage-section:")):
            self.action_detail()
            return
        if not self._service_busy:
            self._installed_task(lambda:self.adapter.storage_action(key),lambda msg:self.msg(msg or self.adapter.error))

    def action_storage_cancel_job(self):
        if self.installed and self.page=="progress" and self.adapter.storage_job_id() and not self._service_busy:
            self._installed_task(self.adapter.cancel_storage_job,lambda msg:self.msg(msg or self.adapter.error))

    def action_logs(self):
        row=self.selected()
        if self.page=="containers" and self.installed:
            self.log_source="nginx" if row and row.key=="proxy_health" else "app"
        elif self.page=="containers" and row and row.key in ("demo-app","demo-nginx","demo-guard"):
            self.log_source=row.key.split("-",1)[1]
        self.activate("logs")

    def action_history(self):
        self.activate("history")

    def action_help(self):
        self.push_screen(Help())

    def action_back(self):
        if self.show_details:
            self.action_detail()
        elif self.page=="confirm":
            if self.can_submit:
                self.adapter.plan=None
            self.activate(self._source_of_plan)
        elif self.query_one("#search").display:
            self.query_one("#search",Input).value=""
            self.query_one("#search").display=False
            self.query_one("#data").focus()
        else:
            self.action_navigation()
