"""Card-based navigation and literal read-only presentation; never invokes a backend."""
from __future__ import annotations

from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.events import Key, Resize
from textual.widgets import Button, Static

AQUA, BLUE, LILAC, GOLD, CORAL, DIM = '#6bdce8', '#93bbff', '#c5a5ff', '#ffd080', '#ff9b98', '#afbfcd'
UNKNOWN = 'Немає підтверджених даних'


def literal(value):
    return ''.join(ch for ch in str(value) if ch.isprintable() or ch == '\n')


def gib(value):
    return f'{value / 2**30:.2f} GiB' if type(value) is int and 0 <= value <= 2**53 else 'невідомо'


def amount(value):
    if type(value) is not int or not 0 <= value <= 2**53:
        return 'невідомо'
    for scale,unit in ((2**30,'GiB'),(2**20,'MiB'),(2**10,'KiB')):
        if value >= scale:
            return f'{value/scale:.2f} {unit}'
    return f'{value} Б'


def card(title, body, accent=BLUE):
    return Text.assemble((title+'\n', 'bold '+accent), body if isinstance(body, Text) else Text(literal(body)))


ROLES = {'system':'Система /', 'data':'Дані GF3', 'docker':'Docker', 'state':'Контролер', 'logs':'Журнали'}
CATEGORIES = {'sqlite':'SQLite','sidecars':'WAL / SHM / журнал SQLite','media':'Медіа GF3',
    'v1-auto':'Автоматичні копії GF3 v1','v1-manual':'Ручні копії GF3 v1','v2-backups':'Локальні копії v2',
    'v2-restore-checks':'Пробні відновлення v2 (захищені)','journal':'Постійний журнал systemd'}


def filesystem_card(row):
    """Use exact existing report bytes; recommended free ≠ 100 minus used on reserved blocks."""
    capacity, used, available = (row.get(k) for k in ('capacity_bytes','used_bytes','available_bytes'))
    roles = ', '.join(ROLES.get(r, 'невідомо') for r in row.get('roles', []))
    title = 'Файлова система · ' + (roles or 'невідомо')
    if not (all(type(v) is int for v in (capacity,used,available)) and 0 < capacity <= 2**53
            and 0 <= used <= capacity and 0 <= available <= capacity-used):
        return card(title, UNKNOWN, GOLD)
    used_percent=100*used/capacity; available_percent=100*available/capacity
    filled=round(used_percent*22/100)
    tone=CORAL if available_percent<=5 else GOLD if available_percent<=15 else AQUA
    body=Text.assemble(('Зайнято ',DIM), (f'{gib(used)} / {gib(capacity)}','bold'), '\n',
                       ('▌'*filled,AQUA), ('░'*(22-filled),'#54677d'), (f'  {used_percent:.1f}%',AQUA),
                       '\n', ('Доступно ', DIM), (f'{gib(available)}  ·  {available_percent:.1f}%',tone))
    reserved=capacity-used-available
    if reserved:
        body.append('\nРезерв / інше: '+gib(reserved),DIM)
    return card(title,body,AQUA)


def storage_cards(report, *, detailed=False, catalog=None):
    fs = report.get('filesystems', []) if isinstance(report,dict) else []
    root = [row for row in fs if 'system' in row.get('roles', [])]
    cards = [filesystem_card(row) for row in (fs if detailed else root)] or [card('Локальне сховище', UNKNOWN,GOLD)]
    if detailed and report:
        if report['unavailable_roles']:
            cards.append(card('Недоступні для вимірювання', ', '.join(ROLES.get(r,'невідомо') for r in report['unavailable_roles']),GOLD))
        body=Text()
        for key,row in report['categories'].items():
            body.append(CATEGORIES.get(key,'Невідома категорія')+'  ',style='bold')
            size=amount(row['allocated_bytes']); coverage=row['coverage']
            body.append(('Неповний огляд · ' if coverage=='partial' else '')+size+'\n',
                        GOLD if coverage!='complete' else DIM)
        cards.append(card('Захищені дані · виділені блоки',body,LILAC))
        cards.append(card('Межа огляду',f"Переглянуто {report['sampled_entries']} записів із межі {report['entry_limit']}. Це не оцінка місця для очищення. Образи, томи Docker і BX11 не скануються й не видаляються."))
    if detailed:
        if catalog is None:
            cards.append(card('Кеші gfctl', 'Каталог очищення недоступний. Обсяг кандидатів невідомий; перевірте окремий дозвіл Storage.', GOLD))
        else:
            body=Text.assemble(('Кандидатів: ','bold'), str(catalog['candidate_count']),
                ' · Виділені блоки: '+amount(catalog['candidate_allocated_bytes'])+'\n')
            for item in catalog['items']:
                label='кандидат' if item.get('selectable') is True else 'захищено' if item['status']=='protected' else 'не підтверджено'
                body.append(literal(item['id'])+'  ·  '+amount(item['allocated_bytes'])+'  ·  ')
                body.append(label+'\n',AQUA if label=='кандидат' else DIM)
            if not catalog['items']:
                body.append('Каталог порожній.\n',DIM)
            body.append('Виділені блоки не гарантують такий самий приріст вільного місця.',DIM)
            cards.append(card('Кеші gfctl · тільки читання',body,LILAC))
    return cards


class OverviewPage(App[str]):
    """Fixed cards, bounded choices, and an explicit cancel. No confirmation or effects."""
    AUTO_FOCUS = None
    BINDINGS = [Binding('escape','back','Назад',show=False,priority=True)]
    CSS = '''
    Screen { background: #10151d; color: #e2ecf6; align-horizontal: center; }
    #page { width:100%; max-width:122; height:100%; padding: 1 2; scrollbar-size-vertical:1; }
    #page-header { height:auto; }
    #title { background:#6bdce8; color:#101923; text-style:bold; height:auto; width:auto; padding:0 1; }
    #mode-chip { background:#20394c; color:#a0edf1; text-style:bold; height:auto; width:auto; padding:0 1; }
    #header-spacer { width:1fr; height:1; }
    #subtitle, #navigation { height:auto; color:#afbfcd; }
    #navigation { margin-top:1; border:round #495565; background:#18212c; padding:0 1; }
    .section { margin-top:1; height:auto; text-style:bold; color:#c9dbea; }
    .pair { height:auto; }
    .info { height:auto; min-width:0; width:1fr; margin-right:1; padding:0 1; border:round #495565; background:#18212c; }
    .info:last-child { margin-right:0; }
    .actions Button { width:1fr; min-width:0; height:auto; min-height:4; margin-right:1;
                 border:round #6985ad; background:#18212c; color:#e2ecf6;
                 text-align:left; content-align:left middle; text-style:none; padding:0 1; }
    .actions Button:last-child { margin-right:0; }
    .actions Button:focus { background:#badff4; color:#101923; text-style:bold; }
    .actions Button:disabled { border:round #495565; color:#8d9dab; text-style:dim; }
    .limited #title { background:#393939; color:#a0edf1; }
    .limited #mode-chip { background:#393939; }
    .limited .info, .limited .actions Button { background:#252525; }
    .limited .actions Button:focus { background:#badff4; color:#101923; }
    .narrow #page { padding:0 1; }
    .narrow #page-header { layout:vertical; }
    .narrow #title, .narrow #mode-chip { width:100%; }
    .narrow #header-spacer { display:none; }
    .narrow .pair { layout:vertical; }
    .narrow .info, .narrow .actions Button { width:100%; margin-right:0; }
    .narrow .card-spacer { display:none; }
    .card-spacer { width:1fr; height:1; }
    .short #page { padding:0 1; }
    .short .section { margin-top:0; }
    '''

    def __init__(self,title,subtitle,cards,actions=(),*,enter=None,stack=False):
        super().__init__(); self.caption=title;self.subtitle=subtitle;self.cards=cards
        self.actions=tuple(actions); self.allowed={k for k,_,_,yes in self.actions if yes}
        self.enter=enter;self.stacked=stack

    def on_resize(self,event:Resize):
        self.screen.set_class(event.size.width<80,'narrow')
        self.screen.set_class(event.size.height<28,'short')
        self.screen.set_class(self.console.color_system!='truecolor','limited')

    def compose(self):
        with VerticalScroll(id='page'):
            with Horizontal(id='page-header'):
                yield Static('● gfctl  /  '+self.caption,id='title',markup=False)
                yield Static('',id='header-spacer',markup=False)
                yield Static('ЛИШЕ ЧИТАННЯ',id='mode-chip',markup=False)
            yield Static(self.subtitle+'  ·  Esc назад',id='subtitle',markup=False)
            yield Static('01  ОГЛЯД  /  доступні факти',classes='section')
            step=1 if self.stacked else 2
            for offset in range(0,len(self.cards),step):
                with Horizontal(classes='pair'):
                    for body in self.cards[offset:offset+step]:
                        yield Static(body,classes='info',markup=False)
            if self.actions:
                yield Static('02  ДІЇ  /  обери за призначенням',classes='section')
                for offset in range(0,len(self.actions),2):
                    with Horizontal(classes='pair actions'):
                        for key,label,description,enabled in self.actions[offset:offset+2]:
                            text=Text.assemble((f'[{key.upper()}] ', 'bold'), ('× ' if not enabled else '')+label,'\n',description)
                            yield Button(text,id='choice-'+key,disabled=not enabled)
                        if len(self.actions[offset:offset+2])==1:
                            yield Static('',classes='card-spacer')
            yield Static('Esc · назад   |   '+('Enter · перейти до штатної перевірки' if self.enter else 'Enter · назад')+
                         ('   |   Tab / клавіші у дужках · вибір дії' if self.actions else ''),id='navigation',markup=False)

    def on_key(self,event:Key):
        key=(event.character or event.key).lower()
        if key=='escape': self.exit('back')
        elif key=='enter' and self.focused is None: self.exit(self.enter if self.enter in self.allowed else 'back')
        elif key in self.allowed: self.exit(key)
        else: return
        event.stop();event.prevent_default()

    def on_button_pressed(self,event:Button.Pressed):
        key=event.button.id.removeprefix('choice-')
        if key in self.allowed: self.exit(key)

    def action_back(self):
        self.exit('back')


def page(title,subtitle,cards,actions=(),**kwargs):
    return OverviewPage(title,subtitle,cards,actions,**kwargs).run(mouse=False) or 'back'
