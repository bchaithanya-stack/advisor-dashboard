"""Revenue dashboard — deploy as revenue_dashboard.py in a private Streamlit app."""
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import html
import math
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
        result.update({mode+' P&L':su(k)-cost,mode+' CM %':100*div(su(k)-cost,su(k)),
                       mode+' covered revenue':rev,mode+' covered cost':c,mode+' P&L rows':len(m),
                       mode+' revenue / FTE':productivity,mode+' required FTE':need,mode+' FTE gap':need-fte})
    return result

st.set_page_config(page_title='Revenue Dashboard',layout='wide')
st.markdown("""<style>
.block-container{padding-top:3rem;max-width:1550px}
[data-testid=stAppViewContainer], [data-testid=stHeader]{background:#090a2f;color:#ffffff}
[data-testid=stAppViewContainer] h1{color:white}
[data-testid=stAppViewContainer] h2,[data-testid=stAppViewContainer] h3{color:#cfd2ff}
[data-testid=stAppViewContainer] p,[data-testid=stWidgetLabel] label,[data-testid=stWidgetLabel] p{color:#ffffff}
[data-testid=stCaptionContainer] p{color:#b8bcff}
[data-testid=stMetric]{background:#17194c;border:1px solid #545eff;padding:15px;border-radius:18px;box-shadow:0 0 15px rgba(120,120,255,.16)}
[data-testid=stMetricValue]{font-size:clamp(20px,2vw,30px);font-weight:650;color:white}
[data-testid=stMetricLabel] p{color:#cfd2ff}
[data-testid=stVerticalBlockBorderWrapper]{border-color:#5058d4}
[data-testid=stContainer] {border-color:#5058d4}
.stSelectbox div[data-baseweb=select],.stTextInput div[data-baseweb=input]{background:#17194c;color:white}
.stButton button,.stDownloadButton button{background:#17194c;color:white;border-color:#545eff}
[data-testid=stExpander] summary{background:#17194c;color:#cfd2ff}
[data-testid=stDataFrame]{border:1px solid #5058d4;border-radius:12px}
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
if state.get('dashboard_schema_version')!='v4.4':
    for key in ('data','attempt','updated','problem'):
        state.pop(key,None)
    state.dashboard_schema_version='v4.4'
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

def pnl_color(x):
    return '#ff8383' if pd.notna(x) and x<0 else '#86efac' if pd.notna(x) and x>0 else '#b8bcff'
def pnl_style(x):
    return f'color: {pnl_color(x)}; font-weight: 650'
def pnl_table(df,digits=2,total_index=None):
    cols=[c for c in df.columns if c.endswith(' P&L') or c.endswith(' CM %')]
    numeric=list(df.select_dtypes(include='number').columns)
    sty=df.style.set_properties(**{'background-color':'#151846','color':'#e6e8ff'})
    if numeric:sty=sty.format({c:'{:,.%df}' % digits for c in numeric},na_rep='—')
    if total_index is not None:
        sty=sty.apply(lambda row:['background-color:#303477; font-weight:800; border-top:2px solid #777dff' if row.name==total_index else '' for _ in row],axis=1)
    return sty.map(pnl_style,subset=cols) if cols else sty
def donut(value,label):
    # A revenue-achievement ring is capped visually at 100%; printed value remains exact.
    known=pd.notna(value) and math.isfinite(float(value))
    pct=max(0,min(100,float(value))) if known else 0
    color='#22c55e' if known and value>=100 else '#777dff'
    shown=f'{value:.1f}%' if known else '—'
    return f"""<div style="text-align:center;flex:1;min-width:100px"><div style="width:106px;height:106px;margin:8px auto;background:conic-gradient({color} 0% {pct}%,#35376d {pct}% 100%);border-radius:50%;display:grid;place-items:center"><div style="width:78px;height:78px;background:#17194c;color:#ffffff;border-radius:50%;display:grid;place-items:center;font-weight:800;font-size:18px">{html.escape(shown)}</div></div><small style="color:#cfd2ff">{html.escape(label)} achievement</small></div>"""
def lender_cards(frame,level,modes,sort_mode,ascending,clickable=True):
    summaries=[(str(name),stats(v)) for name,v in frame.groupby(level,sort=True)]
    def key(pair):
        x=pair[1][sort_mode+' P&L']
        return (pd.isna(x), (float(x) if ascending else -float(x)) if pd.notna(x) else 0,pair[0])
    summaries.sort(key=key)
    for i in range(0,len(summaries),3):
        cols=st.columns(3)
        for col,(name,s) in zip(cols,summaries[i:i+3]):
            with col.container(border=True):
                if clickable:
                    st.button(name,key='lender_detail_'+name,use_container_width=True,
                              on_click=open_lender,args=(name,),help='Open the full bucket detail view')
                else:
                    st.markdown('**'+html.escape(name)+'**')
                st.markdown('<div style="display:flex;gap:6px;justify-content:center;flex-wrap:wrap">'+''.join(donut(s[m+' achievement %'],m) for m in modes)+'</div>',unsafe_allow_html=True)
                st.markdown('**Target:** '+money(s['Target revenue'])+'  \n**Finance cost:** '+money(s['Total finance cost']))
                for m in modes:
                    gap='Current gap revenue' if m=='Current' else 'Gap revenue'
                    p=s[m+' P&L']; icon='🔴' if pd.notna(p) and p<0 else '🟢' if pd.notna(p) else '⚪'
                    st.markdown(f"**{m} revenue:** {money(s[m+' revenue'])}  \n**{m} gap:** {money(s[gap])}")
                    st.markdown(f"<div style=\"font-weight:700;color:{pnl_color(p)}\">{html.escape(m)} P&amp;L: {html.escape(money(p))} · CM {html.escape(num(s[m+' CM %'],'%'))}</div>",unsafe_allow_html=True)
                if s['Cost reconciled rows']<s['Allocations']:st.caption('Some finance costs are missing or unreconciled; P&L is provisional.')
def open_lender(name):
    state.drill_lender=name
def close_lender():
    state.pop('drill_lender',None)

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
    # Keep sort controls beside the relevant chart collection.
    def sort_controls(heading):
        h,sort_l,sort_r=st.columns([2,1,1])
        h.subheader(heading)
        sort_mode=sort_l.selectbox('Sort P&L by',modes,index=0,key='sort_basis') if view=='Both' else view
        order=sort_r.selectbox('Lender / bucket order',['Loss accounts first','Profit accounts first'],key='sort_order')
        return sort_mode,order=='Loss accounts first'
    if state.get('drill_lender'):
        selected=state.drill_lender
        detail=d[d.Lender==selected]
        st.button('← Back to lenders',on_click=close_lender,key='back_lenders')
        if detail.empty:
            st.info('The selected lender is outside the current filters. Go back or change the filters.');return
        st.header(selected+' — Bucket performance')
        sm=stats(detail)
        for col,(label,val) in zip(st.columns(2+2*len(modes)),[('Target',money(sm['Target revenue'])),('Finance cost',money(sm['Total finance cost']))]+[(m+' revenue',money(sm[m+' revenue'])) for m in modes]+[(m+' P&L',money(sm[m+' P&L'])) for m in modes]):
            col.metric(label,val)
        sort_mode,ascending=sort_controls('Bucket performance')
        lender_cards(detail,'Bucket',modes,sort_mode,ascending,clickable=False)
        with st.expander('Finance cost components for this lender'):
            cost_table=pd.DataFrame({'Cost component':list(COST_FIELDS),'Amount (₹)':[sm[k] for k in COST_FIELDS]})
            st.dataframe(cost_table.round(2),hide_index=True,use_container_width=True)
        return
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
    cards([('Total finance cost',money(s['Total finance cost']))])
    for col,(m,k) in zip(st.columns(2*len(modes)),[(m,k) for m in modes for k in (' P&L',' CM %')]):
        value=s[m+k];shown=money(value) if k==' P&L' else num(value,'%')
        col.markdown(f'<div style="padding:14px;background:#17194c;border:1px solid #545eff;border-radius:18px"><small>{html.escape(m+k)}</small><br><span style="font-size:28px;font-weight:700;color:{pnl_color(value)}">{html.escape(shown)}</span></div>',unsafe_allow_html=True)
    st.caption('P&L = total selected revenue − total finance cost. CM % = P&L ÷ total selected revenue × 100. Missing or unreconciled costs make these totals provisional; no missing cost is imputed.')
    sort_mode,ascending=sort_controls('Lender performance')
    st.caption('Select a lender by name to open its full-screen-style bucket detail. Sort by P&L to prioritize losses.')
    lender_cards(d,'Lender',modes,sort_mode,ascending)
    with st.expander('P&L by POD or lender'):
        pgroup=st.radio('P&L level',['POD','Lender'],horizontal=True,key='pnl_group')
        p=grouped(pgroup)
        pkeys=[pgroup,'Total finance cost']+[k for m in modes for k in (m+' revenue',m+' P&L',m+' CM %')]
        st.dataframe(pnl_table(p[pkeys].sort_values(sort_mode+' P&L',ascending=ascending).round(2)),hide_index=True,use_container_width=True,height=320)
    if s['Cost reconciled rows']<s['Allocations']:
        st.warning('Some allocations have missing or unreconciled finance costs. Total P&L uses the available finance cost sum and is provisional.')
        with st.expander('Allocations without reconciled finance cost'):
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
    detail_rows=d
    if q:
        out=out[out[textcols].apply(lambda x:x.str.contains(q,case=False,regex=False)).any(axis=1)]
        detail_rows=d[d[textcols].apply(lambda x:x.str.contains(q,case=False,regex=False)).any(axis=1)]
    if view=='Both':
        rkeys=['Target revenue','Forecast revenue','Current revenue','Gap revenue','Current gap revenue','Forecast achievement %','Current achievement %']
        sortkey='Gap revenue'
        fkeys=['Allocated FTE','Forecast required FTE','Forecast FTE gap','Current revenue / FTE','Forecast revenue / FTE']
    else:
        sortkey='Current gap revenue' if view=='Current' else 'Gap revenue'
        rkeys=['Target revenue',view+' revenue',sortkey,view+' achievement %']
        fkeys=['Allocated FTE',view+' required FTE',view+' FTE gap',view+' revenue / FTE']
    keys=textcols+rkeys+list(COST_FIELDS)+['Total finance cost']+[k for m in modes for k in (m+' P&L',m+' CM %')]+fkeys
    out=out[keys].sort_values(sortkey,ascending=False).reset_index(drop=True)
    total_index=None
    if not detail_rows.empty:
        total_index=len(out)
        total={**stats(detail_rows),**{k:('TOTAL' if k==textcols[0] else '') for k in textcols}}
        out=pd.concat([out,pd.DataFrame([total])[keys]],ignore_index=True)
    st.caption('All money values in rupees. Missing values are blank, not zero. TOTAL reflects the displayed selection; percentages and FTE estimates are recalculated from the filtered totals.')
    number_cols={c:st.column_config.NumberColumn(format='%.1f') for c in out.select_dtypes(include='number').columns}
    st.dataframe(pnl_table(out,digits=1,total_index=total_index),column_config=number_cols,hide_index=True,use_container_width=True,height=500)
    csv=out.copy()
    csv[csv.select_dtypes(include='number').columns]=csv.select_dtypes(include='number').round(1)
    for col in textcols:csv[col]=csv[col].map(lambda v:"'"+v if str(v).lstrip().startswith(('=','+','-','@')) else v)
    st.download_button('Export filtered CSV',csv.to_csv(index=False).encode('utf-8-sig'),'Revenue_PnL_'+view+'_'+level+'.csv','text/csv',on_click='ignore')
dashboard()
