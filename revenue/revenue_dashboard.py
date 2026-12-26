"""Revenue dashboard — deploy as revenue_dashboard.py in a private Streamlit app."""
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import hmac
import logging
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
RANGES=["'Target'!"+x for x in ('A2:BA2','B3:C','J3:J','L3:L','T3:T','X3:Y','AA3:AA','AC3:AC','BA3:BA','P3:P')]
HEADERS={1:'Lender',2:'Bucket',9:'VP/Director',11:'Commercial Base',19:'Min Target Commercials',23:'Min Expected Revenue',24:'Min DRR Based Revenue',26:'No of Advisors',28:'Cost',52:'Current Revenue'}
FORMULA_RANGES=["'Target'!R3:R", "'Target'!T3:T", "'Target'!X3:X"]
TEXT_COLS=['Bucket','Lender','POD']

def fetch():
    sheet_id = str(st.secrets["revenue_sheet_id"]).strip()
    if hashlib.sha256(sheet_id.encode()).hexdigest() != SOURCE_FINGERPRINT:
        raise ValueError("Invalid spreadsheet ID")
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values:batchGet"
    creds = service_account.Credentials.from_service_account_info(
        dict(st.secrets["gcp_service_account"]), scopes=SCOPE)
    with AuthorizedSession(creds) as session:
        res = session.get(url, params={"ranges":RANGES,"valueRenderOption":"UNFORMATTED_VALUE"}, timeout=(8,25))
        res.raise_for_status()
        formulas = session.get(url, params={"ranges":FORMULA_RANGES,"valueRenderOption":"FORMULA"}, timeout=(8,25))
        formulas.raise_for_status()
        return parse(res.json()["valueRanges"], formulas.json()["valueRanges"])

def parse(blocks, formulas):
    if len(formulas)!=len(FORMULA_RANGES): raise ValueError("Incomplete formula response")
    fcols=[b.get("values",[]) for b in formulas]
    def f_at(j,i):
        return fcols[j][i][0] if len(fcols[j])>i and fcols[j][i] else None
    def normalize(v): return re.sub(r"\s+","",str(v or "")).upper()
    def linear(i):
        n=i+3
        r=normalize(f_at(0,i)); t=f_at(1,i); x=normalize(f_at(2,i))
        # Only recognized fixed-rate formulas; exclude slabs, bonuses and fixed payouts.
        allowed_r={f"=P{n}*L{n}",f"=L{n}*P{n}",f"=P{n}*L{n}*90%",f"=E{n}*P{n}",f"=D{n}*P{n}"}
        allowed_x={f"=IFERROR(T{n}*R{n},0)",f"=IFERROR(T{n}*R{n},0)*90%"}
        return r in allowed_r and x in allowed_x and isinstance(t,(int,float)) and t>0
    if len(blocks)!=len(RANGES): raise ValueError('Incomplete response')
    h,*cols=[b.get('values',[]) for b in blocks]
    head=h[0] if h else []
    wrong=[]
    for i,name in HEADERS.items():
        found=str(head[i]).strip() if i<len(head) else ''
        if found!=name: wrong.append(f"column {i+1}: expected '{name}', found '{found}'")
    if wrong: raise ValueError('Target headers changed: '+'; '.join(wrong))
    records=[]
    for i,row in enumerate(cols[0]):
        if not row or not str(row[0]).strip(): continue
        def at(j,k=0):
            return cols[j][i][k] if len(cols[j])>i and len(cols[j][i])>k else None
        records.append([str(row[0]).strip(),str(at(0,1) or 'Unassigned'),str(at(1) or 'Unassigned'),at(2),at(3),at(4),at(4,1),at(5),at(6),at(7),at(8),linear(i)])
    if not records: raise ValueError('No allocations')
    df=pd.DataFrame(records,columns=['Lender','Bucket','POD','Base','Rate','Target','Forecast','Allocated FTE','Cost','Current','Commitment','Linear'])
    for col in df.columns[3:-1]:
        df[col]=pd.to_numeric(df[col],errors='coerce')
    if any(df[k].isna().all() for k in ['Target','Forecast','Current']): raise ValueError('Revenue unavailable')
    df['At risk']=(df.Target-df.Forecast).clip(lower=0)
    eligible=df.Linear & (df.Commitment>0) & (df.Commitment<=1) & (df.Target>0) & df.Cost.notna() & (df.Cost>=0)
    df['Break-even slope']=(df.Target/df.Commitment).where(eligible)
    df['Break-even cost']=df.Cost.where(eligible)
    return df

def div(x,y):
    return x/y if pd.notna(y) and y>0 and pd.notna(x) else float('nan')

def stats(d):
    s=d.sum(numeric_only=True,min_count=1).to_dict()
    a=s['Allocated FTE']; f=s['Forecast']
    fm=d[(d['Allocated FTE']>0)&d.Forecast.notna()]
    cm=d[(d['Allocated FTE']>0)&d.Current.notna()]
    fp=div(fm.Forecast.sum(min_count=1),fm['Allocated FTE'].sum(min_count=1))
    cp=div(cm.Current.sum(min_count=1),cm['Allocated FTE'].sum(min_count=1))
    need=div(s['Target'],fp)
    return {'Target':s['Target'],'Current':s['Current'],'Forecast':f,'Forecast %':100*div(f,s['Target']),
            'At risk':s['At risk'],'Net gap':s['Target']-f,'Current / FTE':cp,'Forecast / FTE':fp,
            'Break-even %':100*div(s['Break-even cost'],s['Break-even slope']),
            'Allocated FTE':a,'Required FTE':need,'FTE gap':need-a,'Cost':s['Cost'],'Forecast profit':f-s['Cost']}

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
        '[gcp_service_account]': 'gcp_service_account' in st.secrets,
        'revenue_dashboard_password (16+ characters)': len(str(st.secrets.get('revenue_dashboard_password','')))>=16}
except (FileNotFoundError, KeyError):
    checks={'secrets.toml file': False}
missing=[k for k,ok in checks.items() if not ok]
if missing:
    st.info("Dashboard access not configured. No source data is loaded. Missing: "+', '.join(missing))
    st.stop()

password=str(st.secrets.get("revenue_dashboard_password",""))
if not st.session_state.get("revenue_authorized",False):
    with st.form("revenue_access"):
        entered=st.text_input("Revenue dashboard password",type="password")
        submit=st.form_submit_button("Sign in")
    if submit:
        if hmac.compare_digest(entered.encode("utf-8"),password.encode("utf-8")):
            st.session_state.revenue_authorized=True
            st.rerun()
        st.error("Incorrect password.")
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
        logging.exception('Dashboard refresh failed')
        status=getattr(getattr(exc,'response',None),'status_code',None)
        known={403:'Check Google Sheets API access and viewer permission.',
               404:'Check access to the source spreadsheet.',
               429:'Google quota reached. The next cycle will retry.'}
        state.problem=f'{known.get(status,str(exc))} ({type(exc).__name__})'

@st.fragment(run_every=300)
def dashboard():
    title,btn=st.columns([5,1])
    title.caption('REVENUE PLANNING    /    COLLECTIONS')
    title.title('Revenue dashboard')
    manual=btn.button('Refresh now',type='primary',use_container_width=True)
    if manual or 'attempt' not in state or time.monotonic()-state.attempt>=295:
        state.attempt=time.monotonic()
        update()
    if state.get('problem'):
        st.warning(('Showing last successful data. ' if 'data' in state else 'No live data. ')+state.problem)
    if 'data' not in state: return
    src=state.data
    st.caption(f"Last successful read · {state.updated}   |   Every 5 minutes while open")
    left,right=st.columns(2)
    pod=left.selectbox('POD leader',['All PODs']+sorted(src.POD.unique()))
    d=src if pod=='All PODs' else src[src.POD==pod]
    lender=right.selectbox('Lender',['All lenders']+sorted(d.Lender.unique()))
    if lender!='All lenders': d=d[d.Lender==lender]
    s=stats(d)
    def cards(items):
        for c,(label,val) in zip(st.columns(len(items)),items): c.metric(label,val)
    cards([('Minimum target',money(s['Target'])),('Current revenue',money(s['Current'])),('Month-end forecast',money(s['Forecast'])),('Forecast achievement',num(s['Forecast %'],'%'))])
    cards([('Gross revenue at risk',money(s['At risk'])),('Net gap after offsets',money(s['Net gap'])),('Allocated cost',money(s['Cost'])),('Forecast profit',money(s['Forecast profit']))])
    def grouped(k):
        return pd.DataFrame([{k:name,**stats(v)} for name,v in d.groupby(k)])
    l,r=st.columns(2)
    with l.container(border=True):
        st.subheader('Target vs revenue')
        group=st.radio('Compare by',['POD','Lender'],horizontal=True)
        g=grouped(group).nlargest(10,'Target').set_index(group)
        st.bar_chart(g[['Target','Forecast','Current']]/1e5,stack=False,color=['#203c58','#13988c','#86c9c7'],y_label='₹ lakh',height=270)
        st.caption('Up to 10 largest targets in this selection.')
    with r.container(border=True):
        st.subheader('Largest bucket shortfalls')
        st.caption('Gross revenue at risk before other buckets offset losses')
        top=d[d['At risk']>0].nlargest(5,'At risk')
        if top.empty: st.info('No positive gaps in the available figures.')
        for _,row in top.iterrows():
            label,amount=st.columns([3,1])
            label.write(f"{row.Lender} · {row.Bucket}")
            amount.write(money(row['At risk']))
            st.progress(float(row['At risk']/top['At risk'].max()))
    st.subheader('Advisor productivity and staffing')
    cards([('Current revenue / advisor',money(s['Current / FTE'])),('Forecast / advisor',money(s['Forecast / FTE'])),('Est. break-even (eligible rows)',num(s['Break-even %'],'%')),('Estimated FTE gap',num(s['FTE gap'],'',1))])
    valid=d['Break-even slope'].notna().sum()
    st.info(f"Allocated capacity  ·  {num(s['Allocated FTE'],'',1)} FTE     |     Estimated requirement  ·  {num(s['Required FTE'],'',1)} FTE at forecast productivity     |     Break-even coverage  ·  {valid} of {len(d)} rows; excludes non-linear payout structures")
    low=(d.Current>d.Forecast).sum()
    st.caption(f"{len(d)} allocations · {d.Target.isna().sum()} missing targets · {d['Allocated FTE'].isna().sum()} missing FTE · {d.Current.isna().sum()} missing current revenue · {d.Forecast.isna().sum()} missing forecasts · {low} forecasts below current revenue. Source forecasts are preserved.")
    st.subheader('Portfolio breakdown')
    a,b=st.columns(2)
    k=a.selectbox('Detail level',TEXT_COLS)
    q=b.text_input('Search results')
    if k=='Bucket':
        out=pd.DataFrame([{'Bucket':v.Bucket.iloc[0],'Lender':v.Lender.iloc[0],'POD':v.POD.iloc[0],**stats(v)} for _,v in d.groupby(level=0)])
    else: out=grouped(k)
    text=[c for c in TEXT_COLS if c in out.columns]
    if q: out=out[out[text].apply(lambda x:x.str.contains(q,case=False,regex=False)).any(axis=1)]
    out=out.sort_values('At risk',ascending=False).round(2)
    st.caption('Amounts in rupees. Positive gaps indicate shortfalls. Search applies to this table and its export.')
    st.dataframe(out,hide_index=True,use_container_width=True,height=420)
    csv=out.copy()
    for col in text:
        csv[col]=csv[col].map(lambda v:"'"+v if str(v).lstrip().startswith(('=','+','-','@')) else v)
    st.download_button('Export filtered CSV',csv.to_csv(index=False).encode('utf-8-sig'),'Revenue_'+k+'.csv','text/csv',on_click='ignore')
    with st.expander('Calculations and limitations'):
        st.write('Target X, forecast Y, current BA, allocated cost AC and advisor equivalents AA come from Target. Totals exclude missing values. Net gap equals target less forecast. Gross risk sums positive gaps by row. Forecast profit subtracts allocated cost only.')
        st.write('Revenue per advisor uses matched records with positive allocated FTE and known revenue. Required FTE divides the target by forecast revenue per FTE for the selection. This assumes productivity stays constant. Allocated capacity can differ from attendance. Staffing estimates are planning scenarios.')
        st.write('Break-even is an estimated common commitment percentage for rows with recognized linear fixed-rate target formulas: sum eligible cost divided by sum minimum target revenue / commitment. It excludes variable slab rates, fixed payments, unknown formulas and missing values. This is not an exact portfolio-wide efficiency; per-bucket units may differ.')

dashboard()
