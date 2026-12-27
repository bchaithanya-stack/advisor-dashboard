"""Revenue dashboard — deploy as revenue_dashboard.py in a private Streamlit app."""
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import re
import time
import pandas as pd
import streamlit as st
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

# Set revenue_sheet_id and gcp_service_account in Streamlit secrets.
# Keep them out of GitHub. The API scope and all requested ranges are read-only.
SOURCE_FINGERPRINT='e6b9b071fc8d3fa997dd52e2ec9778097b150387617d00ea765f22b82c1a6333'
SCOPE=['https://www.googleapis.com/auth/spreadsheets.readonly']
# Resolve columns by their exact row-2 headers so inserted columns do not silently change metrics.
FIELDS={'Lender':'Lender','Bucket':'Bucket','POD':'VP/Director','Base':'Commercial Base',
        'Rate':'Min Target Commercials','Target':'Min Expected Revenue','Forecast':'Min DRR Based Revenue',
        'Allocated FTE':'No of Advisors','Advisor Cost':'Cost','Current':'Current Revenue',
        'Finance Cost':'Finance Total Cost (Allocated)','Commitment':'POD Min. Committment %',
        'Commercial':'Current Commercials'}
FORMULA_FIELDS=['POD Target','Min Target Commercials','Min Expected Revenue']
TEXT_COLS=['Bucket','Lender','POD']
def letter(n):
    out=''
    while n:
        n,r=divmod(n-1,26);out=chr(65+r)+out
    return out
def schema(head):
    names=[str(x).strip() for x in head]
    keys=set(FIELDS.values())|set(FORMULA_FIELDS)
    if any(names.count(k)!=1 for k in keys):
        raise ValueError('Required Target header missing or duplicated')
    return {k:letter(names.index(k)+1) for k in keys}
def fetch():
    sheet_id=str(st.secrets['revenue_sheet_id']).strip()
    if hashlib.sha256(sheet_id.encode()).hexdigest()!=SOURCE_FINGERPRINT:raise ValueError('Invalid source')
    url=f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values:batchGet"
    creds=service_account.Credentials.from_service_account_info(dict(st.secrets['gcp_service_account']),scopes=SCOPE)
    with AuthorizedSession(creds) as session:
        def read(ranges,mode='UNFORMATTED_VALUE'):
            r=session.get(url,params={'ranges':ranges,'valueRenderOption':mode},timeout=(8,25))
            r.raise_for_status()
            return r.json()['valueRanges']
        head=read(["'Target'!2:2"])[0].get('values',[[]])[0]
        cols=schema(head)
        ranges=["'Target'!"+cols[k]+'3:'+cols[k] for k in FIELDS.values()]
        franges=["'Target'!"+cols[k]+'3:'+cols[k] for k in FORMULA_FIELDS]
        return parse(read(ranges),read(franges,'FORMULA'),cols)
def parse(blocks,formulas,cols):
    if len(blocks)!=len(FIELDS) or len(formulas)!=3:raise ValueError('Incomplete source')
    data=[b.get('values',[]) for b in blocks];fcols=[b.get('values',[]) for b in formulas]
    def at(j,i,arr=data):return arr[j][i][0] if len(arr[j])>i and arr[j][i] else None
    def norm(v):return re.sub(r'\s+','',str(v or '')).upper()
    def linear(i):
        n=i+3
        r,t,x=at(0,i,fcols),at(1,i,fcols),at(2,i,fcols)
        p,l,e,d=[f'{c}{n}' for c in (cols['POD Min. Committment %'],cols['Commercial Base'],'E','D')]
        rr=f"{cols['POD Target']}{n}";tt=f"{cols['Min Target Commercials']}{n}"
        return norm(r) in {f'={p}*{l}',f'={l}*{p}',f'={p}*{l}*90%',f'={e}*{p}',f'={d}*{p}'} and norm(x) in {f'=IFERROR({tt}*{rr},0)',f'=IFERROR({tt}*{rr},0)*90%'} and isinstance(t,(int,float)) and not isinstance(t,bool) and 0<t<=1
    rows=[]
    for i in range(len(data[0])):
        if not str(at(0,i) or '').strip():continue
        row={k:at(j,i) for j,k in enumerate(FIELDS)}
        for k in TEXT_COLS:row[k]=str(row[k] or 'Unassigned').strip()
        row['Linear']=linear(i);rows.append(row)
    if not rows:raise ValueError('No allocation rows')
    df=pd.DataFrame(rows)
    for c in FIELDS:
        if c not in TEXT_COLS:df[c]=pd.to_numeric(df[c],errors='coerce')
    df.loc[df['Finance Cost']<0,'Finance Cost']=float('nan')
    if any(df[c].isna().all() for c in ('Target','Current','Forecast','Finance Cost')):raise ValueError('Required metrics unavailable')
    df['At risk']=(df.Target-df.Forecast).clip(lower=0)
    elig=df.Linear&(df.Commitment>0)&(df.Commitment<=1)&(df.Target>0)&df['Finance Cost'].notna()
    df['Break-even slope']=(df.Target/df.Commitment).where(elig)
    df['Break-even cost']=df['Finance Cost'].where(elig)
    return df
def div(x,y):return x/y if pd.notna(y) and y>0 and pd.notna(x) else float('nan')
def stats(d):
    def su(k):return d[k].sum(min_count=1)
    def matched(revenue,cost):
        x=d[d[revenue].notna()&d[cost].notna()]
        return x[revenue].sum(min_count=1),x[cost].sum(min_count=1),len(x)
    target,cur,forecast,finance,fte=map(su,['Target','Current','Forecast','Finance Cost','Allocated FTE'])
    cm,cc,cn=matched('Current','Finance Cost');fm,fc,fn=matched('Forecast','Finance Cost')
    m=d[d['Finance Cost'].notna()&d['Advisor Cost'].notna()]
    ap=m['Advisor Cost'].sum(min_count=1);fp=m['Finance Cost'].sum(min_count=1)
    def prod(k):
        x=d[(d['Allocated FTE']>0)&d[k].notna()]
        return div(x[k].sum(min_count=1),x['Allocated FTE'].sum(min_count=1))
    need=div(target,prod('Forecast'))
    return {'Target':target,'Forecast':forecast,'Current':cur,'Gap':target-forecast,
        'Current gap':target-cur,'Forecast %':100*div(forecast,target),'Current %':100*div(cur,target),
        'Gross risk':su('At risk'),'Finance cost':finance,'Advisor cost':su('Advisor Cost'),
        'Current contribution':cm-cc,'Forecast contribution':fm-fc,
        'Current CM %':100*div(cm-cc,cm),'Forecast CM %':100*div(fm-fc,fm),
        'Current covered revenue':cm,'Current covered cost':cc,'Forecast covered revenue':fm,'Forecast covered cost':fc,
        'Current matched rows':cn,'Forecast matched rows':fn,'Cost rows':int(d['Finance Cost'].notna().sum()),
        'Allocations':len(d),'Cost comparison delta':fp-ap,'Cost comparison rows':len(m),
        'Allocated FTE':fte,'Required FTE':need,'FTE gap':need-fte,'Current / FTE':prod('Current'),
        'Forecast / FTE':prod('Forecast'),'Break-even %':100*div(su('Break-even cost'),su('Break-even slope')),
        'Break-even rows':int(d['Break-even slope'].notna().sum())}

st.set_page_config(page_title='Revenue Dashboard',layout='wide')
st.markdown("""<style>.block-container{padding-top:3rem;max-width:1550px}
[data-testid=stMetric]{background:white;border:1px solid #dce5ec;padding:15px;border-radius:14px}
[data-testid=stMetricValue]{font-size:clamp(20px,2vw,30px);font-weight:650;color:#14263a}
[data-testid=stMetricLabel]{color:#46627b}
</style>""",unsafe_allow_html=True)

# Configure private hosting. If unavailable, do not deploy this dashboard publicly.
try:
    checks={
        'revenue_dashboard_enabled = true': bool(st.secrets.get('revenue_dashboard_enabled',False)),
        'revenue_sheet_id': 'revenue_sheet_id' in st.secrets,
        '[gcp_service_account]': 'gcp_service_account' in st.secrets}
except (FileNotFoundError, KeyError):
    checks={'secrets.toml file': False}
missing=[k for k,ok in checks.items() if not ok]
if missing:
    st.info("Dashboard access not configured. No source data is loaded. Missing: "+', '.join(missing))
    st.stop()

state=st.session_state
def money(x):
    if pd.isna(x): return '—'
    v=abs(x)
    return ('−' if x<0 else '')+'₹'+(f'{v/1e7:.2f} Cr' if v>=1e7 else f'{v/1e5:.2f} L' if v>=1e5 else f'{v:,.0f}')
def num(x,suffix='',digits=2):
    return '—' if pd.isna(x) else f'{x:,.{digits}f}'+suffix

def update():
    try:
        state.data=fetch()
        state.updated=datetime.now(ZoneInfo('Asia/Kolkata')).strftime('%d %b %Y · %H:%M:%S IST')
        state.problem=''
    except Exception as exc:
        status=getattr(getattr(exc,'response',None),'status_code',None)
        known={403:'Check Google Sheets API access and viewer permission.',
               404:'Check access to the source spreadsheet.',
               429:'Google quota reached. The next cycle will retry.'}
        state.problem=known.get(status,'Check private source authorization or required Target headers.')+' ('+type(exc).__name__+')'

@st.fragment(run_every=300)
def dashboard():
    title,btn=st.columns([5,1])
    title.caption('COMMERCIAL PERFORMANCE  /  REVENUE & COST')
    title.title('Revenue dashboard')
    manual=btn.button('Refresh now',type='primary',use_container_width=True)
    if manual or 'attempt' not in state or time.monotonic()-state.attempt>=295:
        state.attempt=time.monotonic();update()
    if state.get('problem'):
        st.warning(('Showing last successful snapshot. ' if 'data' in state else 'No live data. ')+state.problem)
    if 'data' not in state:return
    src=state.data
    st.caption(f"Last successful read: {state.updated} | Auto-refresh every 5 minutes while open")
    a,b,c=st.columns(3)
    pod=a.selectbox('POD leader',['All PODs']+sorted(src.POD.unique()))
    d=src if pod=='All PODs' else src[src.POD==pod]
    lender=b.selectbox('Lender',['All lenders']+sorted(d.Lender.unique()))
    if lender!='All lenders':d=d[d.Lender==lender]
    bucket=c.selectbox('Bucket',['All buckets']+sorted(d.Bucket.unique()))
    if bucket!='All buckets':d=d[d.Bucket==bucket]
    if d.empty:st.info('No matching allocations.');return
    s=stats(d)
    def cards(items):
        for col,(label,value) in zip(st.columns(len(items)),items):col.metric(label,value)
    st.subheader('01  Revenue overview')
    cards([('Target revenue',money(s['Target'])),('Forecast revenue',money(s['Forecast'])),('Current revenue',money(s['Current'])),('Gap revenue (target − forecast)',money(s['Gap']))])
    cards([('Forecast achievement',num(s['Forecast %'],'%')),('Current achievement',num(s['Current %'],'%')),('Current gap (target − current)',money(s['Current gap'])),('Gross bucket shortfall',money(s['Gross risk']))])
    st.caption('Forecast is the source’s minimum DRR estimate, not an AI prediction. Positive gaps indicate shortfall; negative gaps indicate overachievement.')
    def grouped(k):return pd.DataFrame([{k:name,**stats(v)} for name,v in d.groupby(k)])
    l,r=st.columns(2)
    with l.container(border=True):
        st.subheader('Target vs current vs forecast')
        group=st.radio('Compare by',['POD','Lender'],horizontal=True)
        chart=grouped(group).nlargest(12,'Target').set_index(group)
        st.bar_chart(chart[['Target','Current','Forecast']]/1e5,stack=False,color=['#253d5a','#5c9cb5','#169c8b'],y_label='₹ lakh',height=300)
    with r.container(border=True):
        st.subheader('Largest revenue gaps')
        top=d[d['At risk']>0].nlargest(7,'At risk')
        if top.empty:st.info('No positive bucket shortfalls.')
        for _,row in top.iterrows():
            x,y=st.columns([4,1]);x.write(f"{row.Lender} · {row.Bucket}");y.write(money(row['At risk']))
            st.progress(float(row['At risk']/top['At risk'].max()))
    st.subheader('02  Finance cost and contribution')
    cards([('Finance allocated cost',money(s['Finance cost'])),('Internal advisor cost',money(s['Advisor cost'])),('Current contribution (matched)',money(s['Current contribution'])),('Forecast contribution (matched)',money(s['Forecast contribution']))])
    cards([('Current CM %',num(s['Current CM %'],'%')),('Forecast CM %',num(s['Forecast CM %'],'%')),('Finance cost coverage',f"{s['Cost rows']}/{s['Allocations']}"),('Common-row cost difference',money(s['Cost comparison delta']))])
    st.info(f"Current contribution uses {s['Current matched rows']} rows: {money(s['Current covered revenue'])} revenue − {money(s['Current covered cost'])} cost. Forecast contribution uses {s['Forecast matched rows']} rows: {money(s['Forecast covered revenue'])} forecast − {money(s['Forecast covered cost'])} cost. Missing costs/revenue are excluded, not treated as zero.")
    st.caption('Finance cost is imported from Finance and allocated by case count on combined buckets. Contribution is revenue less mapped Finance cost, not fully loaded net profit. Common-row comparison is Finance cost minus advisor-based internal cost.')
    missing=d[d['Finance Cost'].isna()]
    if not missing.empty:
        with st.expander(f'{len(missing)} allocations without verified finance cost'):
            st.dataframe(missing[['Lender','Bucket','POD','Current','Forecast','Advisor Cost']],hide_index=True,use_container_width=True)
    st.subheader('03  Manpower and productivity')
    cards([('Allocated FTE',num(s['Allocated FTE'],'',1)),('Estimated required FTE',num(s['Required FTE'],'',1)),('FTE gap',num(s['FTE gap'],'',1)),('Break-even % (eligible)',num(s['Break-even %'],'%'))])
    cards([('Current revenue / FTE',money(s['Current / FTE'])),('Forecast / FTE',money(s['Forecast / FTE'])),('Break-even eligible rows',f"{s['Break-even rows']}/{s['Allocations']}")])
    st.caption('FTE is allocated capacity, not actual attendance. Required FTE assumes forecast productivity; break-even uses recognized fixed-rate rows only.')
    st.subheader('04  Detailed allocation performance')
    a,b=st.columns(2);k=a.selectbox('Detail level',['Bucket','Lender','POD']);q=b.text_input('Search')
    if k=='Bucket':
        out=pd.DataFrame([{'Lender':v.Lender.iloc[0],'Bucket':v.Bucket.iloc[0],'POD':v.POD.iloc[0],'Current commercial':v.Commercial.iloc[0],**stats(v)} for _,v in d.groupby(level=0)])
    else:out=grouped(k)
    textcols=[c for c in TEXT_COLS if c in out.columns]
    if q:out=out[out[textcols].apply(lambda x:x.str.contains(q,case=False,regex=False)).any(axis=1)]
    keys=textcols+['Target','Forecast','Current','Gap','Current gap','Forecast %','Current %','Finance cost','Advisor cost','Current contribution','Forecast contribution','Forecast CM %','Cost rows','Allocations','Allocated FTE','Current / FTE','Forecast / FTE','FTE gap','Break-even %','Gross risk']
    if 'Current commercial' in out:keys.insert(len(textcols),'Current commercial')
    out=out[keys].sort_values('Gap',ascending=False).round(2)
    st.caption('All monetary values in rupees. Commercial values are raw rates (0.19 = 19%) or fixed payouts, as defined by the source.')
    st.dataframe(out,hide_index=True,use_container_width=True,height=500)
    csv=out.copy()
    for col in textcols:csv[col]=csv[col].map(lambda v:"'"+v if str(v).lstrip().startswith(('=','+','-','@')) else v)
    st.download_button('Export filtered CSV',csv.to_csv(index=False).encode('utf-8-sig'),'Revenue_'+k+'.csv','text/csv',on_click='ignore')
    with st.expander('Metric definitions'):
        st.write('The Target tab is the only source. Revenue and costs use named headers, not brittle fixed column positions. Target = Min Expected Revenue; Forecast = Min DRR Based Revenue; Current = corrected Current Revenue; Finance cost = Finance Total Cost (Allocated). Gap = Target − Forecast. Gross risk sums only positive allocation-level gaps.')
        st.write('Contribution subtracts mapped Finance cost only on rows with corresponding revenue. Finance cost and advisor cost are compared on the same covered rows. Required FTE = target / forecast revenue per allocated FTE. Break-even = eligible finance cost / sum(target revenue / commitment); not a portfolio-wide break-even rate.')
dashboard()
