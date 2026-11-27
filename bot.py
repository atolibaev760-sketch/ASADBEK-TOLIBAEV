# TG ADS SHIELD PRO MAX — corrected multi-API monitor
# Python 3.10+ | python-telegram-bot==21.10 | telead==0.1.1
import os, time, sqlite3, asyncio, logging, statistics
from datetime import datetime, timezone
from telegram import Update, ReplyKeyboardMarkup, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters
from telead import Client

BOT_TOKEN = os.getenv('BOT_TOKEN', '').strip()
ADMIN_ID = int(os.getenv('ADMIN_ID', os.getenv('ADMIN_IDS', '0')))
DB_PATH = os.getenv('DB_PATH', '/data/shield.db')
BUCKET = 300
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
log = logging.getLogger('TG_ADS_SHIELD')
MENU = ReplyKeyboardMarkup([
    ['📊 Dashboard', '🛡 Himoya'], ['📣 Reklamalar', '💰 Balans'],
    ['🔑 API boshqaruvi', '⚙️ Sozlamalar'], ['📜 Tarix', '⛔ Emergency Stop']
], resize_keyboard=True)

# All numeric changes are selected with buttons; text input is only used for API token/name and ad ID.
PRESETS = {
 'traffic_limit': [('100',100),('250',250),('500',500),('1000',1000),('2500',2500),('5000',5000)],
 'spike_multiplier': [('1.5x',1.5),('2x',2),('2.5x',2.5),('3x',3),('4x',4),('5x',5)],
 'pause_minutes': [('5 min',5),('10 min',10),('15 min',15),('30 min',30),('60 min',60)],
 'check_seconds': [('30 sec',30),('60 sec',60),('120 sec',120),('300 sec',300)],
 'stats_minutes': [('5 min',5),('10 min',10),('15 min',15),('30 min',30),('60 min',60)],
}

# ---------- API token storage ----------
# API tokens are stored as plain text in SQLite, as requested.
def decrypt_token(token):
    return token

# ---------- database ----------
def db():
    os.makedirs(os.path.dirname(DB_PATH) or '.', exist_ok=True)
    con=sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory=sqlite3.Row
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('PRAGMA busy_timeout=30000')
    return con

def cols(con, table): return {r['name'] for r in con.execute(f'PRAGMA table_info({table})')}
def init_db():
    with db() as c:
        c.execute('CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        c.execute('''CREATE TABLE IF NOT EXISTS api_accounts(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,token TEXT NOT NULL UNIQUE,enabled INTEGER DEFAULT 1,created_at INTEGER DEFAULT 0,last_error TEXT DEFAULT '')''')
        c.execute('''CREATE TABLE IF NOT EXISTS ads(ad_id INTEGER NOT NULL,api_id INTEGER NOT NULL,title TEXT DEFAULT '',enabled INTEGER DEFAULT 1,bot_paused INTEGER DEFAULT 0,paused_until INTEGER DEFAULT 0,last_views INTEGER DEFAULT 0,last_snapshot_at INTEGER DEFAULT 0,last_spent_budget REAL DEFAULT 0,last_error TEXT DEFAULT '',last_bucket INTEGER DEFAULT 0,PRIMARY KEY(ad_id,api_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS api_settings(api_id INTEGER PRIMARY KEY,traffic_limit INTEGER,stats_minutes INTEGER,spike_multiplier REAL,pause_minutes INTEGER,check_seconds INTEGER)''')
        c.execute('''CREATE TABLE IF NOT EXISTS ad_settings(api_id INTEGER NOT NULL,ad_id INTEGER NOT NULL,traffic_limit INTEGER,spike_multiplier REAL,pause_minutes INTEGER,PRIMARY KEY(api_id,ad_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY AUTOINCREMENT,ts INTEGER NOT NULL,ad_id INTEGER,event TEXT NOT NULL,details TEXT DEFAULT '')''')
        defaults={'protection':'0','dry_run':'1','traffic_limit':'500','spike_multiplier':'2.0','pause_minutes':'15','check_seconds':'60','stats_minutes':'15','auto_resume':'1','alerts':'1','emergency_stop':'0','monitoring':'1'}
        for k,v in defaults.items(): c.execute('INSERT OR IGNORE INTO config VALUES(?,?)',(k,v))
        # Safe migration from earlier versions. Never drop the user's tables.
        existing=cols(c,'ads')
        for name,decl in {'api_id':'INTEGER DEFAULT 1','title':"TEXT DEFAULT ''",'enabled':'INTEGER DEFAULT 1','bot_paused':'INTEGER DEFAULT 0','paused_until':'INTEGER DEFAULT 0','last_views':'INTEGER DEFAULT 0','last_snapshot_at':'INTEGER DEFAULT 0','last_spent_budget':'REAL DEFAULT 0','last_error':"TEXT DEFAULT ''",'last_bucket':'INTEGER DEFAULT 0'}.items():
            if name not in existing: c.execute(f'ALTER TABLE ads ADD COLUMN {name} {decl}')
        # Migrate a legacy single-key ads table to composite key without losing rows.
        pk=[r['name'] for r in sorted(c.execute('PRAGMA table_info(ads)').fetchall(),key=lambda x:x['pk']) if r['pk']]
        if pk != ['ad_id','api_id']:
            c.execute('ALTER TABLE ads RENAME TO ads_old_migration')
            c.execute('''CREATE TABLE ads(ad_id INTEGER NOT NULL,api_id INTEGER NOT NULL,title TEXT DEFAULT '',enabled INTEGER DEFAULT 1,bot_paused INTEGER DEFAULT 0,paused_until INTEGER DEFAULT 0,last_views INTEGER DEFAULT 0,last_snapshot_at INTEGER DEFAULT 0,last_spent_budget REAL DEFAULT 0,last_error TEXT DEFAULT '',last_bucket INTEGER DEFAULT 0,PRIMARY KEY(ad_id,api_id))''')
            c.execute('''INSERT OR REPLACE INTO ads SELECT ad_id,COALESCE(api_id,1),COALESCE(title,''),COALESCE(enabled,1),COALESCE(bot_paused,0),COALESCE(paused_until,0),COALESCE(last_views,0),COALESCE(last_snapshot_at,0),COALESCE(last_spent_budget,0),COALESCE(last_error,''),0 FROM ads_old_migration''')
            c.execute('DROP TABLE ads_old_migration')
        # Import a legacy plain-text Ads token, if one exists.
        old=c.execute("SELECT value FROM config WHERE key='ads_token'").fetchone()
        if old and old['value']:
            c.execute('INSERT OR IGNORE INTO api_accounts(name,token,enabled,created_at) VALUES(?,?,1,?)',('Legacy API',old['value'],int(time.time())))

def cfg(k,d=''):
    with db() as c: r=c.execute('SELECT value FROM config WHERE key=?',(k,)).fetchone()
    return r['value'] if r else d
def set_cfg(k,v):
    with db() as c: c.execute('INSERT INTO config VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(k,str(v)))
def log_event(ad,event,detail=''):
    with db() as c: c.execute('INSERT INTO history(ts,ad_id,event,details) VALUES(?,?,?,?)',(int(time.time()),ad,event,str(detail)[:900]))
def accounts():
    with db() as c: return c.execute('SELECT * FROM api_accounts WHERE enabled=1 ORDER BY id').fetchall()
def account(api_id):
    with db() as c: return c.execute('SELECT * FROM api_accounts WHERE id=? AND enabled=1',(api_id,)).fetchone()
def tracked_ads():
    with db() as c: return c.execute('SELECT * FROM ads WHERE enabled=1 ORDER BY api_id,ad_id').fetchall()
def api_client(api_id):
    a=account(api_id)
    if not a: raise RuntimeError('API akkaunt topilmadi.')
    return Client(decrypt_token(a['token']),timeout=25,max_retries=2)
def api_settings(api_id):
    with db() as c: r=c.execute('SELECT * FROM api_settings WHERE api_id=?',(api_id,)).fetchone()
    return {k:(r[k] if r and r[k] is not None else float(cfg(k,'2')) if k=='spike_multiplier' else int(cfg(k,{'traffic_limit':'500','stats_minutes':'15','pause_minutes':'15','check_seconds':'60'}[k]))) for k in PRESETS}
def ad_settings(api_id,ad_id):
    s=api_settings(api_id)
    with db() as c: r=c.execute('SELECT * FROM ad_settings WHERE api_id=? AND ad_id=?',(api_id,ad_id)).fetchone()
    if r:
        for k in ('traffic_limit','spike_multiplier','pause_minutes'):
            if r[k] is not None: s[k]=r[k]
    return s
async def run_api(fn,*args): return await asyncio.to_thread(fn,*args)
def is_admin(u): return bool(u.effective_user and ADMIN_ID and u.effective_user.id==ADMIN_ID)
async def deny(u):
    if u.effective_message: await u.effective_message.reply_text('⛔ Ruxsat yo‘q.')
def state(k): return '🟢 YOQILGAN' if cfg(k,'0')=='1' else '🔴 O‘CHIRILGAN'
def kb(rows): return InlineKeyboardMarkup([[InlineKeyboardButton(t,callback_data=d) for t,d in row] for row in rows])

# ---------- menus ----------
def settings_kb():
    return kb([[('🔑 API Manager','api_mgr')],[('🛡 Himoya: '+state('protection'),'toggle:protection'),('🧪 Dry Run: '+state('dry_run'),'toggle:dry_run')],[('🔔 Alerts: '+state('alerts'),'toggle:alerts'),('🔄 Auto Resume: '+state('auto_resume'),'toggle:auto_resume')],[('▶️ Monitoring: '+state('monitoring'),'toggle:monitoring')],[('🌐 Global limit','choose:traffic_limit'),('📈 Spike','choose:spike_multiplier')],[('⏸ Pauza','choose:pause_minutes'),('⏱ Tekshiruv','choose:check_seconds')],[('🪟 Statistika oynasi','choose:stats_minutes')],[('🔧 API alohida sozlamalari','api_settings'),('🎯 Reklama limiti','ad_settings')],[('⬅️ Bosh menyu','home')]])
def api_mgr_kb():
    rows=[[('➕ API qo‘shish','api_add')]]
    for a in accounts(): rows.append([(f"🔑 {a['name']} · #{a['id']}",f"api_view:{a['id']}")])
    rows += [[('🧪 Barcha API ni tekshirish','api_test_all')],[('⬅️ Sozlamalar','settings')]]
    return kb(rows)
async def show_settings(m): await m.reply_text('⚙️ SOZLAMALAR\n\n'+ '\n'.join([f'{k}: {cfg(k)}' for k in ['traffic_limit','spike_multiplier','pause_minutes','check_seconds','stats_minutes']])+'\n\nBoshqaruv:',reply_markup=settings_kb())
async def show_api_mgr(m): await m.reply_text(f'🔑 API MANAGER\nJami API: {len(accounts())}',reply_markup=api_mgr_kb())

# ---------- reports ----------
async def dashboard(m):
    rows=tracked_ads(); paused=sum(bool(r['bot_paused']) for r in rows)
    await m.reply_text(f"📊 DASHBOARD\nAPI: {len(accounts())}\nKuzatuvdagi reklama: {len(rows)}\nBot pauzasidagi: {paused}\nMonitoring: {state('monitoring')}\nHimoya: {state('protection')}\nDry Run: {state('dry_run')}\nEmergency: {state('emergency_stop')}\nLimit: {cfg('traffic_limit')} / 5 min\nSpike: {cfg('spike_multiplier')}x")
async def balance(m):
    for a in accounts():
        try:
            x=await run_api(api_client(a['id']).get_current_account)
            await m.reply_text(f"💰 {a['name']}\nHisob: {x.title}\nBalans: {x.remaining_budget} {x.currency}")
        except Exception as e: await m.reply_text(f"🔴 API #{a['id']}: {type(e).__name__}: {e}")
async def campaigns(m):
    if not accounts(): return await m.reply_text('Avval API qo‘shing.',reply_markup=api_mgr_kb())
    for a in accounts():
        try:
            client=api_client(a['id']); ads=await run_api(lambda:list(client.iter_ads()))
            with db() as c: known={r['ad_id'] for r in c.execute('SELECT ad_id FROM ads WHERE api_id=? AND enabled=1',(a['id'],)).fetchall()}
            await m.reply_text(f"📣 {a['name']} · API #{a['id']}")
            for ad in ads[:40]:
                aid=int(ad.ad_id); tracked=aid in known
                await m.reply_text(f"{ad.title}\nID: {aid}\nViews: {ad.views}\nStatus: {ad.status}",reply_markup=kb([[('🗑 Kuzatuvdan olish' if tracked else '➕ Kuzatuvga qo‘shish',f"{'untrack' if tracked else 'track'}:{a['id']}:{aid}")]]))
        except Exception as e: await m.reply_text(f"🔴 {a['name']}: {type(e).__name__}: {e}")
async def history(m):
    with db() as c: rows=c.execute('SELECT * FROM history ORDER BY id DESC LIMIT 15').fetchall()
    if not rows: return await m.reply_text('Tarix hozircha bo‘sh.')
    await m.reply_text('📜 TARIX\n\n'+'\n\n'.join(f"{datetime.fromtimestamp(r['ts']).strftime('%d.%m %H:%M:%S')} · Ad {r['ad_id'] or '-'}\n{r['event']}\n{r['details']}" for r in rows)[:3900])

# ---------- callback handlers ----------
async def callback(u:Update,ctx:ContextTypes.DEFAULT_TYPE):
    q=u.callback_query
    if not is_admin(u): return await q.answer('Ruxsat yo‘q',show_alert=True)
    await q.answer(); d=q.data or ''; m=q.message
    if d=='home': return await m.reply_text('Bosh menyu.',reply_markup=MENU)
    if d=='settings': return await show_settings(m)
    if d=='api_mgr': return await show_api_mgr(m)
    if d=='api_add': ctx.user_data['await']='api_name'; return await m.reply_text('API uchun nom yuboring. Bekor qilish: /cancel')
    if d=='api_test_all':
        for a in accounts():
            try:
                cl=api_client(a['id']); ac=await run_api(cl.get_current_account); ads=await run_api(lambda:list(cl.iter_ads()))
                await m.reply_text(f"🟢 {a['name']}\n{ac.title}\nBalans: {ac.remaining_budget} {ac.currency}\nReklamalar: {len(ads)}")
                with db() as c: c.execute("UPDATE api_accounts SET last_error='' WHERE id=?",(a['id'],))
            except Exception as e:
                with db() as c: c.execute('UPDATE api_accounts SET last_error=? WHERE id=?',(str(e)[:500],a['id']))
                await m.reply_text(f"🔴 {a['name']}: {type(e).__name__}: {e}")
        return
    if d.startswith('api_view:'):
        i=int(d.split(':')[1]); a=account(i)
        if not a: return await m.reply_text('API topilmadi.')
        return await m.reply_text(f"🔑 {a['name']} · #{i}\nToken: saqlangan (yashirin)\nXato: {a['last_error'] or 'yo‘q'}",reply_markup=kb([[('🧪 Test','api_test:'+str(i))],[('🔄 Tokenni almashtirish','api_update:'+str(i))],[('✏️ Nomini o‘zgartirish','api_rename:'+str(i))],[('🗑 O‘chirish','api_delete:'+str(i))],[('⬅️ Orqaga','api_mgr')]]))
    if d.startswith('api_test:'):
        i=int(d.split(':')[1])
        try:
            cl=api_client(i); ac=await run_api(cl.get_current_account); ads=await run_api(lambda:list(cl.iter_ads()))
            return await m.reply_text(f'🟢 API ishlayapti\n{ac.title}\nBalans: {ac.remaining_budget} {ac.currency}\nAds: {len(ads)}')
        except Exception as e: return await m.reply_text(f'🔴 API xato: {type(e).__name__}: {e}')
    if d.startswith('api_update:'): ctx.user_data.update({'await':'api_update','api_id':int(d.split(':')[1])}); return await m.reply_text('Yangi Ads API tokenini yuboring. Token chatdan keyin o‘chirib tashlanadi.')
    if d.startswith('api_rename:'): ctx.user_data.update({'await':'api_rename','api_id':int(d.split(':')[1])}); return await m.reply_text('Yangi nomni yuboring.')
    if d.startswith('api_delete:'):
        i=int(d.split(':')[1]); return await m.reply_text(f'API #{i} va unga biriktirilgan kuzatuv reklamalarini o‘chirishni tasdiqlaysizmi?',reply_markup=kb([[('✅ Ha, o‘chirilsin',f'api_delete_yes:{i}')],[('Bekor qilish',f'api_view:{i}')]]))
    if d.startswith('api_delete_yes:'):
        i=int(d.split(':')[1])
        with db() as c: c.execute('UPDATE api_accounts SET enabled=0 WHERE id=?',(i,)); c.execute('UPDATE ads SET enabled=0 WHERE api_id=?',(i,))
        log_event(None,'API_DISABLED',f'API={i}'); return await show_api_mgr(m)
    if d.startswith('toggle:'):
        k=d.split(':',1)[1]; v='0' if cfg(k,'0')=='1' else '1'; set_cfg(k,v)
        if k=='emergency_stop' and v=='1': set_cfg('protection','0')
        if k=='protection' and v=='1': set_cfg('emergency_stop','0')
        log_event(None,'SETTING',f'{k}={v}'); return await show_settings(m)
    if d=='api_settings':
        rows=[[(f"{a['name']} · #{a['id']}",f"api_cfg:{a['id']}")] for a in accounts()]
        rows.append([('⬅️ Sozlamalar','settings')]); return await m.reply_text('API tanlang:',reply_markup=kb(rows))
    if d.startswith('api_cfg:'):
        i=int(d.split(':')[1]); s=api_settings(i)
        return await m.reply_text(f"API #{i}\nLimit {s['traffic_limit']}\nSpike {s['spike_multiplier']}x\nPauza {s['pause_minutes']} min\nOyna {s['stats_minutes']} min\nTekshiruv {s['check_seconds']} sec",reply_markup=kb([[('Limit','api_choose:'+str(i)+':traffic_limit'),('Spike','api_choose:'+str(i)+':spike_multiplier')],[('Pauza','api_choose:'+str(i)+':pause_minutes'),('Oyna','api_choose:'+str(i)+':stats_minutes')],[('Tekshiruv','api_choose:'+str(i)+':check_seconds')],[('Globalga qaytarish','api_reset:'+str(i))],[('⬅️ API ro‘yxati','api_settings')]]))
    if d.startswith('api_choose:'):
        _,i,k=d.split(':'); return await m.reply_text(f'API #{i} uchun {k} qiymatini tanlang:',reply_markup=kb([[ (t,f'api_val:{i}:{k}:{v}') for t,v in PRESETS[k][j:j+2]] for j in range(0,len(PRESETS[k]),2)]))
    if d.startswith('api_val:'):
        _,i,k,v=d.split(':'); v=float(v) if k=='spike_multiplier' else int(v)
        with db() as c:
            c.execute('INSERT OR IGNORE INTO api_settings(api_id) VALUES(?)',(int(i),)); c.execute(f'UPDATE api_settings SET {k}=? WHERE api_id=?',(v,int(i)))
        log_event(None,'API_SETTING',f'API={i} {k}={v}'); return await m.reply_text(f'🟢 API #{i}: {k}={v} saqlandi.',reply_markup=kb([[('API sozlamasi','api_cfg:'+i)]]))
    if d.startswith('api_reset:'):
        i=int(d.split(':')[1]);
        with db() as c: c.execute('DELETE FROM api_settings WHERE api_id=?',(i,))
        return await m.reply_text('Global qiymatlarga qaytarildi.')
    if d.startswith('choose:'):
        k=d.split(':')[1]; return await m.reply_text(f'{k} uchun qiymatni tanlang:',reply_markup=kb([[(t,f'val:{k}:{v}') for t,v in PRESETS[k][j:j+2]] for j in range(0,len(PRESETS[k]),2)]))
    if d.startswith('val:'):
        _,k,v=d.split(':'); set_cfg(k,v); log_event(None,'SETTING',f'{k}={v}'); return await show_settings(m)
    if d=='ad_settings':
        rows=[[(f"API {r['api_id']} · Ad {r['ad_id']}",f"ad_cfg:{r['api_id']}:{r['ad_id']}")] for r in tracked_ads()]
        rows.append([('⬅️ Sozlamalar','settings')]); return await m.reply_text('Reklamani tanlang:',reply_markup=kb(rows))
    if d.startswith('ad_cfg:'):
        _,i,a=d.split(':'); s=ad_settings(int(i),int(a))
        return await m.reply_text(f'Ad {a} / API {i}\nLimit: {s["traffic_limit"]}\nSpike: {s["spike_multiplier"]}x\nPauza: {s["pause_minutes"]} min',reply_markup=kb([[('Limit','ad_choose:'+i+':'+a+':traffic_limit'),('Spike','ad_choose:'+i+':'+a+':spike_multiplier')],[('Pauza','ad_choose:'+i+':'+a+':pause_minutes')],[('Globalga qaytarish','ad_reset:'+i+':'+a)]]))
    if d.startswith('ad_choose:'):
        _,i,a,k=d.split(':'); return await m.reply_text('Qiymatni tanlang:',reply_markup=kb([[(t,f'ad_val:{i}:{a}:{k}:{v}') for t,v in PRESETS[k][j:j+2]] for j in range(0,len(PRESETS[k]),2)]))
    if d.startswith('ad_val:'):
        _,i,a,k,v=d.split(':'); v=float(v) if k=='spike_multiplier' else int(v)
        with db() as c:
            c.execute('INSERT OR IGNORE INTO ad_settings(api_id,ad_id) VALUES(?,?)',(int(i),int(a))); c.execute(f'UPDATE ad_settings SET {k}=? WHERE api_id=? AND ad_id=?',(v,int(i),int(a)))
        return await m.reply_text('🟢 Reklama sozlamasi saqlandi.')
    if d.startswith('ad_reset:'):
        _,i,a=d.split(':')
        with db() as c: c.execute('DELETE FROM ad_settings WHERE api_id=? AND ad_id=?',(int(i),int(a)))
        return await m.reply_text('Global sozlamaga qaytarildi.')
    if d.startswith('track:'):
        _,i,a=d.split(':'); i=int(i); a=int(a); cl=api_client(i); ad=await run_api(cl.get_ad,a)
        if not ad: return await m.reply_text('Reklama topilmadi.')
        with db() as c: c.execute('INSERT INTO ads(ad_id,api_id,title,enabled) VALUES(?,?,?,1) ON CONFLICT(ad_id,api_id) DO UPDATE SET enabled=1,title=excluded.title',(a,i,ad.title))
        log_event(a,'TRACKED',f'API={i}'); return await m.reply_text(f'🟢 Ad {a} kuzatuvga qo‘shildi.')
    if d.startswith('untrack:'):
        _,i,a=d.split(':')
        with db() as c: c.execute('UPDATE ads SET enabled=0 WHERE api_id=? AND ad_id=?',(int(i),int(a)))
        log_event(int(a),'UNTRACKED',f'API={i}'); return await m.reply_text('Kuzatuvdan olindi.')

# ---------- message input ----------
async def text_input(u:Update,ctx:ContextTypes.DEFAULT_TYPE):
    if not is_admin(u): return await deny(u)
    msg=(u.message.text or '').strip(); mode=ctx.user_data.get('await')
    if not mode:
        routes={'📊 Dashboard':dashboard,'🛡 Himoya':lambda m:m.reply_text(f"🛡 Himoya\nProtection: {state('protection')}\nDry Run: {state('dry_run')}\nMonitoring: {state('monitoring')}\nEmergency: {state('emergency_stop')}",reply_markup=settings_kb()),'📣 Reklamalar':campaigns,'💰 Balans':balance,'🔑 API boshqaruvi':show_api_mgr,'⚙️ Sozlamalar':show_settings,'📜 Tarix':history,'⛔ Emergency Stop':emergency}
        fn=routes.get(msg)
        if fn: return await fn(u.effective_message)
        return await u.message.reply_text('Pastdagi menyu knopkalaridan foydalaning.',reply_markup=MENU)
    if msg.lower() in ('cancel','bekor','/cancel'):
        ctx.user_data.clear(); return await u.message.reply_text('Bekor qilindi.',reply_markup=MENU)
    if mode=='api_name':
        if not 1<=len(msg)<=40: return await u.message.reply_text('Nom 1–40 belgi bo‘lsin.')
        ctx.user_data.update({'await':'api_token','new_api_name':msg}); return await u.message.reply_text('Ads API tokenini yuboring. Token maxfiy saqlanadi.')
    if mode in ('api_token','api_update'):
        token=msg; api_id=ctx.user_data.get('api_id')
        try: await u.message.delete()
        except Exception: pass
        try:
            test=Client(token,timeout=20,max_retries=1); acc=await run_api(test.get_current_account)
            with db() as c:
                if mode=='api_update': c.execute("UPDATE api_accounts SET token=?,last_error='' WHERE id=?",(token,api_id)); name=f'API #{api_id}'
                else:
                    name=ctx.user_data.get('new_api_name','API')
                    c.execute('INSERT INTO api_accounts(name,token,enabled,created_at) VALUES(?,?,1,?)',(name,token,int(time.time())))
            ctx.user_data.clear(); await u.effective_message.reply_text(f'🟢 {name} tekshirildi va SQLite bazasiga saqlandi. Hisob: {acc.title}',reply_markup=MENU); return await show_api_mgr(u.effective_message)
        except sqlite3.IntegrityError: return await u.effective_message.reply_text('Bu API token oldin qo‘shilgan.')
        except Exception as e: return await u.effective_message.reply_text(f'🔴 Token tekshirilmadi: {type(e).__name__}: {e}. Qayta yuboring yoki /cancel.')
    if mode=='api_rename':
        i=ctx.user_data['api_id']
        with db() as c: c.execute('UPDATE api_accounts SET name=? WHERE id=?',(msg[:40],i))
        ctx.user_data.clear(); return await show_api_mgr(u.effective_message)
    if mode=='api_delete':
        i=ctx.user_data['api_id']
        if msg!='DELETE': return await u.message.reply_text('O‘chirish uchun aynan DELETE yuboring.')
        with db() as c: c.execute('UPDATE api_accounts SET enabled=0 WHERE id=?',(i,)); c.execute('UPDATE ads SET enabled=0 WHERE api_id=?',(i,))
        log_event(None,'API_DISABLED',f'API={i}'); ctx.user_data.clear(); return await show_api_mgr(u.effective_message)

async def emergency(m):
    set_cfg('emergency_stop','1'); set_cfg('protection','0'); log_event(None,'EMERGENCY_STOP','Monitoring himoyasi to‘xtatildi; reklamalar majburan pauza qilinmadi.')
    await m.reply_text('⛔ EMERGENCY STOP FAOL. Yangi avtomatik pauzalar to‘xtadi. Mavjud reklamalarga tegilmadi.',reply_markup=kb([[('Himoyani qayta yoqish','toggle:protection')],[('Sozlamalar','settings')]]))

# ---------- monitor: official completed 5-minute stats buckets ----------
async def monitor(app):
    log.info('monitor loop started')
    while True:
        try:
            if cfg('monitoring','1')=='1' and cfg('protection','0')=='1' and cfg('emergency_stop','0')!='1':
                now=int(time.time()); bucket_end=(now//BUCKET)*BUCKET; bucket_start=bucket_end-BUCKET
                for row in tracked_ads():
                    i=int(row['api_id']); aid=int(row['ad_id'])
                    try:
                        cl=api_client(i); s=ad_settings(i,aid)
                        if row['bot_paused']:
                            if cfg('auto_resume','1')=='1' and row['paused_until'] and now>=int(row['paused_until']):
                                if cfg('dry_run','1')=='1':
                                    # Dry Run never changes the remote ad or clears its paused state.
                                    log_event(aid,'DRY_RUN_RESUME_DUE',f'API={i}; remote ad hali pauzada qoldi')
                                    if cfg('alerts','1')=='1': await app.bot.send_message(ADMIN_ID,f'🧪 DRY RUN: API {i}, Ad {aid} ni tiklash vaqti keldi, lekin hech qanday amal bajarilmadi.')
                                else:
                                    await run_api(cl.resume_ad,aid)
                                    with db() as c: c.execute("UPDATE ads SET bot_paused=0,paused_until=0,last_error='' WHERE api_id=? AND ad_id=?",(i,aid))
                                    log_event(aid,'AUTO_RESUME',f'API={i}')
                                    if cfg('alerts','1')=='1': await app.bot.send_message(ADMIN_ID,f'🔄 API {i}, Ad {aid}: avtomatik tiklandi.')
                            continue
                        # Process only a fully closed 5-minute bucket, once.
                        if int(row['last_bucket'] or 0)>=bucket_start: continue
                        start=max(0,bucket_start-max(0,s['stats_minutes']-5)*60)
                        stats=await run_api(lambda:cl.get_ad_stats(aid,start,bucket_end,interval=BUCKET))
                        points=sorted(stats,key=lambda x:int(x.start.timestamp()))
                        latest=next((x for x in points if int(x.start.timestamp())==bucket_start),None)
                        if latest is None: continue
                        views=max(0,int(latest.views or 0)); prior=[max(0,int(x.views or 0)) for x in points if int(x.start.timestamp())<bucket_start]
                        baseline=statistics.median(prior) if prior else 0
                        threshold=max(int(s['traffic_limit']),int((baseline*s['spike_multiplier'])+0.999))
                        with db() as c: c.execute('UPDATE ads SET last_bucket=?,last_views=?,last_snapshot_at=?,last_spent_budget=?,last_error=? WHERE api_id=? AND ad_id=?',(bucket_start,views,now,float(latest.spent_budget or 0),'',i,aid))
                        if views>=threshold:
                            why=f'{views} views / 5 min; limit={s["traffic_limit"]}; baseline={baseline}; spike={s["spike_multiplier"]}x'
                            until=now+int(s['pause_minutes'])*60
                            if cfg('dry_run','1')!='1': await run_api(cl.pause_ad,aid)
                            with db() as c: c.execute('UPDATE ads SET bot_paused=?,paused_until=?,last_error=? WHERE api_id=? AND ad_id=?',(0 if cfg('dry_run','1')=='1' else 1,0 if cfg('dry_run','1')=='1' else until,'DRY_RUN: pause skipped' if cfg('dry_run','1')=='1' else '',i,aid))
                            log_event(aid,'DRY_RUN_ALERT' if cfg('dry_run','1')=='1' else 'AUTO_PAUSED',f'API={i}; {why}')
                            if cfg('alerts','1')=='1': await app.bot.send_message(ADMIN_ID,('🧪 DRY RUN — pauza bajarilmadi\n' if cfg('dry_run','1')=='1' else '🚨 SHUBHALI TRAFIK — reklama pauza qilindi\n')+f'API: {i}\nAd: {aid}\n{why}')
                    except Exception as e:
                        log.exception('monitor error api=%s ad=%s',i,aid)
                        with db() as c: c.execute('UPDATE ads SET last_error=? WHERE api_id=? AND ad_id=?',(f'{type(e).__name__}: {e}'[:500],i,aid))
                        log_event(aid,'MONITOR_ERROR',f'API={i}; {type(e).__name__}: {e}')
                        if cfg('alerts','1')=='1':
                            try: await app.bot.send_message(ADMIN_ID,f'⚠️ API {i}, Ad {aid}: {type(e).__name__}: {e}')
                            except Exception: pass
        except asyncio.CancelledError: raise
        except Exception: log.exception('monitor loop failure')
        await asyncio.sleep(max(10,int(cfg('check_seconds','60'))))
async def post_init(app): app.create_task(monitor(app),name='ads-monitor')

async def start(u,ctx):
    if not is_admin(u): return await deny(u)
    await u.message.reply_text('🛡 TG ADS SHIELD PRO MAX\nBoshqaruv paneli tayyor.',reply_markup=MENU)
async def cancel(u,ctx):
    if not is_admin(u): return await deny(u)
    ctx.user_data.clear(); await u.message.reply_text('Bekor qilindi.',reply_markup=MENU)
async def settings_cmd(u,ctx):
    if not is_admin(u): return await deny(u)
    await show_settings(u.effective_message)

def main():
    if not BOT_TOKEN: raise RuntimeError('BOT_TOKEN Railway Variables da yo‘q.')
    if not ADMIN_ID: raise RuntimeError('ADMIN_ID Railway Variables da yo‘q.')
    init_db()
    app=Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler('start',start)); app.add_handler(CommandHandler('cancel',cancel)); app.add_handler(CommandHandler('settings',settings_cmd))
    app.add_handler(CallbackQueryHandler(callback)); app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,text_input))
    log.info('TG ADS SHIELD PRO MAX started')
    app.run_polling(drop_pending_updates=True)
if __name__=='__main__': main()
