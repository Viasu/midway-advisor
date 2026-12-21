from sync_data import CAT
from history import SHOPS,compare
ROLES={'legion-commander': '坦', 'sniper': '输出', 'lina': '法', 'gyrocopter': '输出', 'kunkka': '坦', 'axe': '坦', 'snapfire': '法', 'hoodwink': '输出', 'timbersaw': '坦', 'troll-warlord': '输出', 'muerta': '输出', 'windranger': '输出', 'mars': '坦', 'crystal-maiden': '辅', 'dark-seer': '坦', 'spirit-breaker': '坦', 'bex': '辅', 'venomancer': '法', 'dawnbreaker': '坦', 'void-spirit': '法', 'ursa': '输出', 'invoker': '法', 'marci': '输出', 'kez': '输出', 'mirana': '辅', 'dazzle': '辅', 'arc-warden': '输出', 'largo': '辅', 'techies': '法', 'keeper-of-the-light': '辅', 'oracle': '辅'}
TEAM={"Ristul's Devotion","Arcanist's Armor","Boots of Bearing","Guardian Greaves","Assault Cuirass"}
SAVE={"Black King Bar","Satanic","Wind Waker","Force Boots","Wand of the Brine","Arcanist's Armor"}
def plan(data,s,records=()):
    hero=s["hero"]
    h=data['heroes'][hero]
    a,b=h['ms'],h['dp']
    r=int(s.get('room',0))
    if s.get('slots') is None: s=dict(s,slots=0)
    diff=int(s.get('difficulty',5))
    if not 0<=r<=16 or not 1<=diff<=6:raise ValueError("检查房间和难度")
    team=set(s.get('team',[]))-{hero,''}
    if len(team)>3:raise ValueError('队友最多三位')
    roles={ROLES[k] for k in team}
    items=set(s.get('owned',[]))
    allied=set(s.get('allied',[]))
    messages=[]
    for k in sorted(team):
        name="Bex & Bogg" if k=="bex" else CAT[k][1]
        if name in b['good']:messages.append(CAT[k][0]+' 属于统计中较佳搭档')
        if name in b['bad']:messages.append(CAT[k][0]+' 组合历史表现偏低，注意分工')
    if len(team)==3:
        for role,title in [('坦','前排'),('辅','续航'),('输出','单体输出')]:
            if role not in roles|{ROLES[hero]}:messages.append('队伍可能缺'+title)
    else:messages.append('队伍未填满，暂不假定缺少光环')
    gold=s.get('gold')
    for x in [gold,s.get('life'),s.get('book')]:
        if x is not None and (type(x)!=int or x<0):raise ValueError('金额必须为非负整数')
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
        messages.append('为超绝蛙保留兼容空孔。' if s.get('slots',1)>0 else '载体无空孔，先查替代装或拆解。')
    if r==13:messages.append('核对交书与传送结果。' if diff>=6 and s.get('hidden') else '准备木偶王，奇观轮优先走位。')
    if r>=14:messages.insert(0,'已进入终局，停止购买建议。')
    def order(x):
        pts=0
        reasons=[]
        def add(n,why):
            nonlocal pts
            pts+=n
            reasons.append(why)
        if x in TEAM:
            if x in allied:add(-4,'队友已有同类团队装')
            elif len(team)==3 and '辅' not in roles:add(2,'可补团队功能')
        if x in SAVE and r>=9 and not items&SAVE:add(3,'终局前缺保命')
        if diff>=6 and s.get('hidden') and x=='Black King Bar':add(2,'隐藏线防护')
        if x=='Ballista' and {'Dragon Lance','Enchanted Quiver'}<=items:add(3,'已有两件弩炮组件')
        if x=='Ballista' and 'Training Scope' in items:add(1,'远程路线偏好')
        if x=='Spell Prism' and 'Quickening Charm' in items:add(2,'已有过渡件')
        signals=[v['items'][x][1]-v['base'] for v in (a,b) if x in v['items']]
        if signals:reasons.append('双站均收录' if len(signals)==2 else '单站收录')
        # Only weak direction for later builds. Not a predicted probability.
        return (pts, int(bool(signals) and min(signals)>0 and r>=6),a['items'].get(x,[0])[0]),'，'.join(reasons) or '未收录，需人工判断'
    targets=(set(a['items'])|set(b['items']))-items
    def sorted_rows(pool):
        return sorted(sorted(pool),key=lambda x:order(x)[0],reverse=True)
    offers=s.get('offers',{})
    picks=[]
    if r in SHOPS:
        for x in sorted_rows(offers):
            price=offers[x]
            if type(price)!=int or price<0:raise ValueError('商品价格需为非负整数')
            key,why=order(x)
            if x in items or key[0]<0:decision='暂缓'
            elif x not in targets and key[0]<=0:decision='待核对'
            elif cash is None:decision='确认预算'
            elif cash<price:decision='留钱，差 '+str(price-cash)
            else:decision='可买，预留后余 '+str(cash-price)
            picks.append([x,decision,why])
        picks.sort(key=lambda row:not row[1].startswith('可买'))
    eligible=[x for x,decision,_ in picks if decision.startswith('可买')]
    if records and sorted(s.get("offered",[]))==sorted(offers):
        votes,ns=compare(s,eligible,records)
        for row in picks:
            if votes.get(row[0]):
                row[2]+=' · 同条件对局支持 '+str(ns[row[0]])+' 场'
                picks.remove(row)
                picks.insert(0,row)
                break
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
    if r in SHOPS and cash is not None and cash<0:messages.append('储备还差 '+str(-cash)+' 金，暂停额外支出。')
    def info(x):
        parts=[]
        if x in a["items"]:
            freq,win=a['items'][x]
            parts.append(f'MS 持有 {freq:g}% / 胜 {win:g}%')
        if x in b["items"]:
            count,win=b['items'][x]
            parts.append(f'DCP {count:,} 局 / 胜 {win:g}%')
        return x+"　"+" · ".join(parts)
    return dict(details=[info(x) for x in sorted_rows(targets)[:5]],hero=CAT[hero][0],dates=[a['date'],b['date']],messages=messages,
        souvenir=[x for x in (start if r==0 else b['later']) if x not in items],
        skills=a['skills'][:6],augment=[x for x in aug if x not in items][:3],
        targets=sorted_rows(targets)[:5],picks=picks,reserve=reserve,
        catalog=sorted(set(a['items'])|set(b['items'])|set(start)|set(b['later'])|set(aug)|SAVE|TEAM|{'Dragon Lance','Enchanted Quiver','Quickening Charm'}))
