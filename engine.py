from sync_data import CAT
from history import SHOPS,compare
from midway.compat import parse_offers
from midway.data.build_priority import reference_for
from midway.data.miluantujian_priors import (
    canonical_item_key,
    hero_profile as mt_hero_profile,
    item_prior_score,
    socket_recommendations,
    souvenir_trigger_bonus,
    synergy_bonus,
    team_synergy_notes,
)
ROLES={'legion-commander': '坦', 'sniper': '输出', 'lina': '法', 'gyrocopter': '输出', 'kunkka': '坦', 'axe': '坦', 'snapfire': '法', 'hoodwink': '输出', 'timbersaw': '坦', 'troll-warlord': '输出', 'muerta': '输出', 'windranger': '输出', 'mars': '坦', 'crystal-maiden': '辅', 'dark-seer': '坦', 'spirit-breaker': '坦', 'bex': '辅', 'venomancer': '法', 'dawnbreaker': '坦', 'void-spirit': '法', 'ursa': '输出', 'invoker': '法', 'marci': '输出', 'kez': '输出', 'mirana': '辅', 'dazzle': '辅', 'arc-warden': '输出', 'largo': '辅', 'techies': '法', 'keeper-of-the-light': '辅', 'oracle': '辅'}
TEAM={"Ristul's Devotion","Arcanist's Armor","Boots of Bearing","Guardian Greaves","Assault Cuirass"}
SAVE={"Black King Bar","Satanic","Wind Waker","Force Boots","Wand of the Brine","Arcanist's Armor"}
_TEAM_KEYS={canonical_item_key(x) for x in TEAM}
_SAVE_KEYS={canonical_item_key(x) for x in SAVE}
def plan(data,s,records=(),*,run=None):
    hero=s["hero"]
    h=data['heroes'][hero]
    a,b=h['ms'],h['dp']
    r=int(s.get('room',0))
    diff=int(s.get('difficulty',5))
    if not 0<=r<=16 or not 1<=diff<=6:raise ValueError("检查房间和难度")
    team=set(s.get('team',[]))-{hero,''}
    if len(team)>3:raise ValueError('队友最多三位')
    roles={ROLES[k] for k in team}
    items={item.entity_id for item in run.inventory if item.location != 'stash'} if run else set(s.get('owned',[]))
    item_keys={canonical_item_key(x) for x in items}
    allied=set(s.get('allied',[]))
    allied_keys={canonical_item_key(x) for x in allied}
    souvenir_owned=set(items)
    if isinstance(s.get('souvenir'),str) and s['souvenir'].strip():
        souvenir_owned.add(s['souvenir'].strip())
    messages=[]
    for k in sorted(team):
        name="Bex & Bogg" if k=="bex" else CAT[k][1]
        if name in b['good']:messages.append(CAT[k][0]+' 属于统计中较佳搭档')
        if name in b['bad']:messages.append(CAT[k][0]+' 组合历史表现偏低，注意分工')
    messages.extend(team_synergy_notes(hero, team))
    if len(team)==3:
        for role,title in [('坦','前排'),('辅','续航'),('输出','单体输出')]:
            if role not in roles|{ROLES[hero]}:messages.append('队伍可能缺'+title)
    else:messages.append('队伍未填满，暂不假定缺少光环')
    gold=s.get('gold')
    for x in [gold,s.get('life'),s.get('book')]:
        if x is not None and (type(x)!=int or x<0):raise ValueError('金额必须为非负整数')
    slots=s.get('slots')
    if slots is not None and (type(slots) is not int or slots<0):raise ValueError('空孔数必须为非负整数')
    reserve=0
    if r==1 and diff>=6 and s.get('hidden') and not s.get('key'):
        messages.insert(0,'核对拉比克的书并保留，卷轴不算。')
        reserve=s.get('book')
    if r==13 and diff>=4 and s.get('missing'):
        messages.insert(0,'先补一命，再按新报价计算。')
        reserve=s.get('life')
    cash=None if reserve is None or gold is None else gold-reserve
    if 1<=r<=3:messages.append('先看过渡件，不建议付费刷新。')
    if r in (7,8):messages.insert(0,'避免寄存唯一鞋或保命装，留给 R9。')
    if 11<=r<=13 and not s.get('frog'):
        if slots is None:messages.append('未填写目标装空孔，请核对是否为超绝蛙留孔。')
        elif slots>0:messages.append('为超绝蛙保留兼容空孔。')
        else:messages.append('载体无空孔，先查替代装或拆解。')
    if r==13:messages.append('核对交书与传送结果。' if diff>=6 and s.get('hidden') else '准备木偶王，奇观轮优先走位。')
    if r>=14:messages.insert(0,'已进入终局，停止购买建议。')
    def order(x):
        pts=0
        reasons=[]
        x_key=canonical_item_key(x)
        def add(n,why):
            nonlocal pts
            pts+=n
            reasons.append(why)
        if x_key in _TEAM_KEYS:
            if x_key in allied_keys:add(-4,'队友已有同类团队装')
            elif len(team)==3 and '辅' not in roles:add(2,'可补团队功能')
        if x_key in _SAVE_KEYS and r>=9 and not (item_keys&_SAVE_KEYS):add(3,'终局前缺保命')
        if diff>=6 and s.get('hidden') and x_key=='black_king_bar':add(2,'隐藏线防护')
        if x_key=='ballista' and {'dragon_lance','enchanted_quiver'}<=item_keys:add(3,'已有两件弩炮组件')
        if x_key=='ballista' and 'training_scope' in item_keys:add(1,'远程路线偏好')
        if x_key=='spell_prism' and 'quickening_charm' in item_keys:add(2,'已有过渡件')
        mt_bonus, mt_why = item_prior_score(hero, x, room=r)
        if mt_bonus > 0:
            pts += mt_bonus
            if mt_why:
                reasons.append(mt_why)
        syn_bonus, syn_why = synergy_bonus(hero, x, items)
        if syn_bonus > 0 and syn_why:
            add(syn_bonus, syn_why)
        trig_bonus, trig_why = souvenir_trigger_bonus(hero, x, souvenir_owned)
        if trig_bonus > 0 and trig_why:
            add(trig_bonus, trig_why)
        signals=[v['items'][x][1]-v['base'] for v in (a,b) if x in v['items']]
        if signals:reasons.append('双站均收录' if len(signals)==2 else '单站收录')
        # Only weak direction for later builds. Not a predicted probability.
        return (round(pts, 3), int(bool(signals) and min(signals)>0 and r>=6),a['items'].get(x,[0])[0]),'，'.join(reasons) or '未收录，需人工判断'
    def display_score(x):
        key, _ = order(x)
        pts, wr_pos, freq = key
        # Map additive priority + empirical signals onto an interpretable 1-99 score.
        val = 50.0 + pts * 7.5 + (6.0 if wr_pos else 0.0) + min(8.0, freq * 0.1)
        return int(round(max(1.0, min(99.0, val))))
    mt_profile = mt_hero_profile(hero)
    mt_target_names = {row['name'] for row in (mt_profile or {}).get('top_items', ()) if row.get('count', 0) >= 3}
    targets={x for x in (set(a['items'])|set(b['items'])|mt_target_names) if canonical_item_key(x) not in item_keys}
    def sorted_rows(pool):
        return sorted(sorted(pool),key=lambda x:order(x)[0],reverse=True)
    offers=run.offers if run else parse_offers(s.get('offers',{}),0)
    shop_open=run.phase=='shop' if run is not None else r in SHOPS
    choices=[]
    if shop_open:
        rows=sorted(offers,key=lambda o:(o.entity_id,o.price is None,o.price or 0))
        for offer in sorted(rows,key=lambda o:order(o.entity_id)[0],reverse=True):
            x,price=offer.entity_id,offer.price
            key,why=order(x)
            balance=None
            if price is None:decision='确认价格'
            elif canonical_item_key(x) in item_keys or key[0]<0:decision='暂缓'
            elif x not in targets and key[0]<=0:decision='待核对'
            elif cash is None:decision='确认预算'
            elif cash<price:decision='留钱，差 '+str(price-cash)
            else:
                balance=cash-price
                decision='可买，预留后余 '+str(balance)
            choices.append(dict(entity_id=x,slot_id=offer.slot_id,price=price,
                                decision=decision,reason=why,balance=balance,
                                score=display_score(x)))
        def tier(row):
            if row['balance'] is not None:return 0
            if row['decision']=='待核对':return 2
            if row['decision']=='暂缓':return 3
            return 1
        choices.sort(key=tier)
    eligible=[row['entity_id'] for row in choices if row['balance'] is not None]
    names=[o.entity_id for o in offers]
    if records and len(set(names))==len(names) and sorted(s.get("offered",[]))==sorted(names):
        votes,ns=compare(s,eligible,records)
        for row in choices:
            if votes.get(row['entity_id']):
                row['reason']+=' · 同条件对局支持 '+str(ns[row['entity_id']])+' 场'
                choices.remove(row)
                choices.insert(0,row)
                break
    picks=[[row['entity_id'],row['decision'],row['reason']] for row in choices]
    start=list(dict.fromkeys(b['start']+list(a['start'])))
    focus={x.split(':')[0] for x in items if x in a['aug'] and ':' in x}
    def aug_rank(x):
        explicit=bool(s.get('skill')) and x.startswith(s['skill']+':')
        aligned=x.split(':')[0] in focus
        popular,wr=a['aug'][x]
        return explicit,aligned,popular,wr
    aug=sorted(a['aug'],key=aug_rank,reverse=True)
    if r==0:
        start.sort(key=lambda x:(x in b['start'],x in a['start'] and a['start'][x][1]>a['base'],
                                 -b['start'].index(x) if x in b['start'] else a['start'][x][0]),reverse=True)
    if shop_open and cash is not None and cash<0:messages.append('储备还差 '+str(-cash)+' 金，暂停额外支出。')
    def info(x):
        parts=[]
        if x in a["items"]:
            freq,win=a['items'][x]
            parts.append(f'MS 持有 {freq:g}% / 胜 {win:g}%')
        if x in b["items"]:
            count,win=b['items'][x]
            parts.append(f'DCP {count:,} 局 / 胜 {win:g}%')
        return x+"　"+" · ".join(parts)
    build_reference = reference_for(hero)
    build_names = set()
    if build_reference is not None:
        build_names.update(item['name'] for key in ('items', 'antiques') for item in build_reference[key])
        build_names.update(build_reference['souvenirs'])
    top_targets = sorted_rows(targets)[:5]
    target_scores = {name: display_score(name) for name in top_targets}
    socket_hints = {
        name: hints
        for name in top_targets
        if (hints := socket_recommendations(name, limit=3, hero=hero))
    }
    return dict(details=[info(x) for x in top_targets],hero=CAT[hero][0],dates=[a['date'],b['date']],messages=messages,
        souvenir=[x for x in (start if r==0 else b['later']) if x not in items],
        skills=a['skills'][:6],augment=[x for x in aug if x not in items][:3],
        targets=top_targets,target_scores=target_scores,picks=picks,choices=choices,reserve=reserve,
        build_reference=build_reference,
        miluantujian_profile=mt_profile,
        socket_hints=socket_hints,
        catalog=sorted(set(a['items'])|set(b['items'])|mt_target_names|set(start)|set(b['later'])|set(aug)|SAVE|TEAM|build_names|{'Dragon Lance','Enchanted Quiver','Quickening Charm'}))
