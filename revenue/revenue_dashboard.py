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
# Exact header mapping; reads only Target, even when columns are inserted.
COST_FIELDS={
    'Advisor cost':'Finance Advisor Cost','Manager cost':'Finance Operation Managers Cost',
    'WABA cost':'Finance WABA Cost','SMS cost':'Finance SMS Cost','IVR cost':'Finance IVR Cost',
    'Tara cost':'Finance Tara Cost','VSIP & DID cost':'Finance VSIP & DID Cost',
    'AWS cost':'Finance AWS Cost','Operational rent cost':'Finance Operational Rent Cost'}
FIELDS={'POD':'VP/Director','Lender':'Lender','Bucket':'Bucket','Target revenue':'Min Expected Revenue',
        'Forecast revenue':'Min DRR Based Revenue','Current revenue':'Current Revenue',
        'Allocated FTE':'No of Advisors','Total finance cost':'Finance Total Cost (Allocated)',**COST_FIELDS}
TEXT_COLS=['POD','Lender','Bucket']
def letter(n):
    out=''
    while n:
        n,r=divmod(n-1,26);out=chr(65+r)+out
    return out
def schema(head):
    names=[str(x).strip() for x in head]
    if any(names.count(k)!=1 for k in FIELDS.values()):
        raise ValueError('Required Target header missing or duplicated')
    return {k:letter(names.index(k)+1) for k in FIELDS.values()}
def fetch():
    sheet_id=str(st.secrets['revenue_sheet_id']).strip()
    if hashlib.sha256(sheet_id.encode()).hexdigest()!=SOURCE_FINGERPRINT:raise ValueError('Invalid source')
    url=f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values:batchGet"
    creds=service_account.Credentials.from_service_account_info(dict(st.secrets['gcp_service_account']),scopes=SCOPE)
    with AuthorizedSession(creds) as session:
        def read(ranges):
            r=session.get(url,params={'ranges':ranges,'valueRenderOption':'UNFORMATTED_VALUE'},timeout=(8,25))
            r.raise_for_status();return r.json()['valueRanges']
        head=read(["'Target'!2:2"])[0].get('values',[[]])[0]
        cols=schema(head)
        return parse(read(["'Target'!"+cols[k]+'3:'+cols[k] for k in FIELDS.values()]))
def parse(blocks):
    if len(blocks)!=len(FIELDS):raise ValueError('Incomplete source')
    data=[b.get('values',[]) for b in blocks]
    def at(j,i):return data[j][i][0] if len(data[j])>i and data[j][i] else None
    rows=[]
    for i in range(len(data[1])):
        if not str(at(1,i) or '').strip():continue
        row={k:at(j,i) for j,k in enumerate(FIELDS)}
        for k in TEXT_COLS:row[k]=str(row[k] or 'Unassigned').strip()
        rows.append(row)
    if not rows:raise ValueError('No allocation rows')
    df=pd.DataFrame(rows)
    for c in FIELDS:
        if c not in TEXT_COLS:df[c]=pd.to_numeric(df[c],errors='coerce')
    if any(df[c].isna().all() for c in ('Target revenue','Forecast revenue','Current revenue','Total finance cost')):raise ValueError('Required metrics unavailable')
    df['Gross bucket shortfall']=(df['Target revenue']-df['Forecast revenue']).clip(lower=0)
    cc=list(COST_FIELDS)
    # No inferred zero for missing components; mark reconciled only if all 9 are numeric
    # and sum to the finance total in this allocation.
    df['Cost reconciled']=df['Total finance cost'].notna() & df[cc].notna().all(axis=1) & ((df[cc].sum(axis=1)-df['Total finance cost']).abs()<=.01)
    return df
def div(x,y):return x/y if pd.notna(y) and y>0 and pd.notna(x) else float('nan')
def stats(d):
    def su(k):return d[k].sum(min_count=1)
    target,forecast,current,fte,cost=map(su,['Target revenue','Forecast revenue','Current revenue','Allocated FTE','Total finance cost'])
    result={'Target revenue':target,'Forecast revenue':forecast,'Current revenue':current,
            'Gap revenue':target-forecast,'Current gap revenue':target-current,
            'Forecast achievement %':100*div(forecast,target),'Current achievement %':100*div(current,target),
            'Gross bucket shortfall':su('Gross bucket shortfall'),'Total finance cost':cost,
            'Allocated FTE':fte,'Cost rows':int(d['Total finance cost'].notna().sum()),
            'Allocations':len(d),'Cost reconciled rows':int(d['Cost reconciled'].sum())}
    result.update({k:su(k) for k in COST_FIELDS})
    for mode in ('Current','Forecast'):
        k=mode+' revenue'
        m=d[d['Cost reconciled']&d[k].notna()]
        rev=m[k].sum(min_count=1);c=m['Total finance cost'].sum(min_count=1)
        matched=d[(d['Allocated FTE']>0)&d[k].notna()]
        productivity=div(matched[k].sum(min_count=1),matched['Allocated FTE'].sum(min_count=1))
        need=div(target,productivity)
        result.update({mode+' P&L':rev-c,mode+' CM %':100*div(rev-c,rev),
                       mode+' covered revenue':rev,mode+' covered cost':c,mode+' P&L rows':len(m),
                       mode+' revenue / FTE':productivity,mode+' required FTE':need,mode+' FTE gap':need-fte})
    return result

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
# New deployment must not reuse an older session's data schema.
if state.get('dashboard_schema_version')!='v3.0':
    for key in ('data','attempt','updated','problem'):
        state.pop(key,None)
    state.dashboard_schema_version='v3.0'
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
    title.caption('COMMERCIAL PERFORMANCE  /  REVENUE AND P&L')
    title.title('Revenue & P&L Dashboard')
    manual=btn.button('Refresh now',type='primary',use_container_width=True)
    if manual or 'attempt' not in state or time.monotonic()-state.attempt>=295:
        state.attempt=time.monotonic();update()
    if state.get('problem'):
        st.warning(('Showing last successful snapshot. ' if 'data' in state else 'No live data. ')+state.problem)
    if 'data' not in state:return
    src=state.data
    st.caption(f"Last successful read: {state.updated} | Auto-refresh every 5 minutes while open")
    view=st.radio('Revenue view',['Both','Current','Forecast'],horizontal=True)
    modes=['Current','Forecast'] if view=='Both' else [view]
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
    def grouped(k):return pd.DataFrame([{k:name,**stats(v)} for name,v in d.groupby(k)])
    st.subheader('01  Revenue overview')
    if view=='Both':
        cards([('Target revenue',money(s['Target revenue'])),('Forecast revenue',money(s['Forecast revenue'])),('Current revenue',money(s['Current revenue'])),('Gap revenue (target − forecast)',money(s['Gap revenue']))])
        cards([('Forecast achievement',num(s['Forecast achievement %'],'%')),('Current achievement',num(s['Current achievement %'],'%')),('Current gap revenue',money(s['Current gap revenue'])),('Gross bucket shortfall',money(s['Gross bucket shortfall']))])
    else:
        gap='Current gap revenue' if view=='Current' else 'Gap revenue'
        cards([('Target revenue',money(s['Target revenue'])),(view+' revenue',money(s[view+' revenue'])),(view+' gap revenue',money(s[gap])),(view+' achievement',num(s[view+' achievement %'],'%'))])
    st.caption('Gap = target less selected revenue. Forecast is the minimum DRR estimate from the source.')
    l,r=st.columns(2)
    with l.container(border=True):
        st.subheader('Revenue by segment')
        group=st.radio('Compare by',['POD','Lender'],horizontal=True,key='rev_group')
        chart=grouped(group).nlargest(12,'Target revenue').set_index(group)
        rev_cols=['Target revenue']+[m+' revenue' for m in modes]
        st.bar_chart(chart[rev_cols]/1e5,stack=False,y_label='₹ lakh',height=280)
    with r.container(border=True):
        st.subheader('Largest revenue gaps')
        risk_col='Forecast revenue' if view=='Both' else view+' revenue'
        top=d.assign(_gap=d['Target revenue']-d[risk_col])
        top=top[top._gap>0].nlargest(6,'_gap')
        if top.empty:st.info('No positive allocation gaps.')
        for _,row in top.iterrows():
            x,y=st.columns([4,1]);x.write(f"{row.Lender} · {row.Bucket}");y.write(money(row['_gap']))
            st.progress(float(row['_gap']/top['_gap'].max()))
    st.subheader('02  Profit & Loss (P&L)')
    cards([('Total finance cost',money(s['Total finance cost'])),('Finance cost coverage',f"{s['Cost rows']}/{s['Allocations']}")])
    cards([(m+' P&L',money(s[m+' P&L'])) for m in modes]+[(m+' CM %',num(s[m+' CM %'],'%')) for m in modes])
    st.caption('P&L = selected revenue − Finance cost. CM % = P&L ÷ selected revenue × 100. P&L and CM use only allocations with corresponding revenue and reconciled cost; no missing cost treated as zero.')
    l,r=st.columns([1,1.25])
    with l.container(border=True):
        st.subheader('Finance cost breakdown')
        cost_table=pd.DataFrame({'Cost component':list(COST_FIELDS),'Amount (₹)':[s[k] for k in COST_FIELDS]})
        cost_table['Share %']=100*cost_table['Amount (₹)']/s['Total finance cost'] if s['Total finance cost'] and pd.notna(s['Total finance cost']) else float('nan')
        st.dataframe(cost_table.round(2),hide_index=True,use_container_width=True)
        st.bar_chart(cost_table.set_index('Cost component')['Amount (₹)']/1e5,x_label='Cost component',y_label='₹ lakh',horizontal=True,height=280)
    with r.container(border=True):
        st.subheader('Segment P&L')
        pgroup=st.radio('P&L level',['POD','Lender'],horizontal=True,key='pnl_group')
        p=grouped(pgroup)
        pkeys=[pgroup,'Total finance cost']+[k for m in modes for k in (m+' revenue',m+' P&L',m+' CM %')]+['Cost rows','Allocations']
        st.dataframe(p[pkeys].round(2),hide_index=True,use_container_width=True,height=320)
        st.bar_chart(p.set_index(pgroup)[[m+' P&L' for m in modes]]/1e5,stack=False,y_label='₹ lakh',height=250)
    if s['Cost reconciled rows']<s['Allocations']:
        with st.expander(f"{s['Allocations']-s['Cost reconciled rows']} allocations without reconciled finance cost"):
            st.dataframe(d.loc[~d['Cost reconciled'],TEXT_COLS+[m+' revenue' for m in modes]+['Total finance cost']],hide_index=True,use_container_width=True)
    st.subheader('03  Manpower & productivity')
    if view=='Both':
        cards([('Allocated FTE',num(s['Allocated FTE'],'',1)),('Estimated required FTE (forecast)',num(s['Forecast required FTE'],'',1)),('Estimated FTE gap (forecast)',num(s['Forecast FTE gap'],'',1))])
        cards([(m+' revenue / FTE',money(s[m+' revenue / FTE'])) for m in modes])
    else:
        cards([('Allocated FTE',num(s['Allocated FTE'],'',1)),('Estimated required FTE',num(s[view+' required FTE'],'',1)),('Estimated FTE gap',num(s[view+' FTE gap'],'',1)),(view+' revenue / FTE',money(s[view+' revenue / FTE']))])
    st.caption('Allocated FTE is from the source. Required FTE is a planning estimate using the selected revenue per allocated FTE.')
    st.subheader('04  Detailed allocation performance')
    a,b=st.columns(2);level=a.selectbox('Detail level',['Bucket','Lender','POD']);q=b.text_input('Search')
    if level=='Bucket':out=pd.DataFrame([{**{k:row[k] for k in TEXT_COLS},**stats(d.loc[[i]])} for i,row in d.iterrows()])
    else:out=grouped(level)
    textcols=[c for c in TEXT_COLS if c in out.columns]
    if q:out=out[out[textcols].apply(lambda x:x.str.contains(q,case=False,regex=False)).any(axis=1)]
    if view=='Both':
        rkeys=['Target revenue','Forecast revenue','Current revenue','Gap revenue','Current gap revenue','Forecast achievement %','Current achievement %']
        sortkey='Gap revenue'
        fkeys=['Allocated FTE','Forecast required FTE','Forecast FTE gap','Current revenue / FTE','Forecast revenue / FTE']
    else:
        sortkey='Current gap revenue' if view=='Current' else 'Gap revenue'
        rkeys=['Target revenue',view+' revenue',sortkey,view+' achievement %']
        fkeys=['Allocated FTE',view+' required FTE',view+' FTE gap',view+' revenue / FTE']
    keys=textcols+rkeys+list(COST_FIELDS)+['Total finance cost']+[k for m in modes for k in (m+' P&L',m+' CM %')]+['Cost rows','Allocations']+fkeys
    out=out[keys].sort_values(sortkey,ascending=False).round(2)
    st.caption('All money values in rupees. Missing values are blank, not zero.')
    st.dataframe(out,hide_index=True,use_container_width=True,height=500)
    csv=out.copy()
    for col in textcols:csv[col]=csv[col].map(lambda v:"'"+v if str(v).lstrip().startswith(('=','+','-','@')) else v)
    st.download_button('Export filtered CSV',csv.to_csv(index=False).encode('utf-8-sig'),'Revenue_PnL_'+view+'_'+level+'.csv','text/csv',on_click='ignore')
dashboard()
