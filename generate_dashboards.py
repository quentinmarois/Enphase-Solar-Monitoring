"""Generate the provisioned Grafana dashboards and alert rules. Run from repo root."""
import json
from pathlib import Path

DS = {"type": "grafana-postgresql-datasource", "uid": "solar-db"}
TZ = "Europe/Paris"
PAGES = [("enphase-solar", "Overview"), ("solar-energy", "Energy"),
         ("solar-panels", "Panels"), ("solar-financial", "Financial")]
COLORS = {"Solar": "green", "Home": "blue", "Direct": "teal", "Import": "orange",
          "Export": "purple", "Self-consumption": "teal", "Independence": "blue"}
TODAY = "date_trunc('day',now(),'Europe/Paris')"
SAMPLES = "solar_samples($__timeFrom(),least(now(),$__timeTo()))"
LIVE = " FROM solar WHERE ts>now()-interval '3 minutes' ORDER BY ts DESC LIMIT 1"
BIN = "date_bin(greatest(interval '1 minute',$__interval_ms * interval '1 millisecond'),ts,timestamptz '2000-01-01')"
ENERGY_HINTS = {
    "Solar": "Electricity your panels produced.",
    "Home": "Electricity your home used from solar and the grid.",
    "Direct": "Solar electricity your home used as it was produced.",
    "Import": "Electricity you bought from the grid.",
    "Export": "Extra solar electricity you sent to the grid.",
}
GAPS = " Estimates skip gaps longer than 3 minutes."
COVERAGE = "Percentage of the selected time with readings. Gaps longer than 3 minutes count as missing."
SELF_USE = "How much of your solar production did you use at home?"
INDEPENDENCE = "How much of your home's electricity came from your panels?"


def save(path, data):
    dest = Path(path)
    dest.parent.mkdir(exist_ok=True, parents=True)
    dest.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def start(index, since):
    global board, panels
    uid, title = PAGES[index]
    panels = []
    board = dict(uid=uid, title="Enphase · " + title, schemaVersion=39, timezone=TZ,
                 refresh="1m" if index != 1 else "5m", tags=["enphase"],
                 time={"from": since, "to": "now"}, panels=panels,
                 links=[dict(type="link", title=name, url="/d/"+key, targetBlank=False)
                        for key, name in PAGES if key != uid])


def override(field, **props):
    return {"matcher": {"id": "byName", "options": field},
            "properties": [{"id": k, "value": v} for k, v in props.items()]}


def plot(title, query, x, y, w, h, kind="timeseries", unit="watt", digits=0,
         note="", color=None, bars=False, stack=False, series=False):
    defaults = dict(unit=unit, decimals=digits, noValue="—",
                    color={"mode": "fixed", "fixedColor": color} if color else
                          {"mode": "palette-classic"})
    options = {}
    overrides = []
    if kind == "stat":
        options = dict(reduceOptions=dict(calcs=["lastNotNull"], fields="", values=False),
                       graphMode="none", textMode="value", colorMode="value",
                       justifyMode="center", wideLayout=False)
    if kind == "timeseries":
        defaults["custom"] = dict(drawStyle="bars" if bars else "line", lineWidth=1 if bars else 2,
                                  fillOpacity=85 if bars else 10, showPoints="never",
                                  barAlignment=1, spanNulls=False,
                                  stacking=dict(mode="normal" if stack else "none", group="A"))
        options = dict(legend=dict(showLegend=True, displayMode="list", placement="bottom"),
                       tooltip=dict(mode="multi", sort="desc"))
    for name, hue in COLORS.items():
        if '"'+name+'"' in query:
            overrides.append(override(name, color=dict(mode="fixed", fixedColor=hue)))
    target = dict(refId="A", datasource=DS, rawQuery=True, rawSql=query,
                  format="time_series" if kind == "timeseries" or series else "table")
    p = dict(id=len(panels)+1, type=kind, title=title, description=note, datasource=DS,
             gridPos=dict(x=x,y=y,w=w,h=h), targets=[target], options=options,
             fieldConfig=dict(defaults=defaults, overrides=overrides))
    panels.append(p)
    return p


def card(title, sql, column, y, unit, digits, note="", hue="blue", width=4):
    # Give each reading its own cell so Grafana cannot stack fields in thin rows.
    p = plot(title,sql,column*width,y,width,4,"stat",unit,digits,note,hue)
    p["options"]["text"] = {"valueSize":48 if width==6 else 36}
    return p


def energy_cards(label, source, duration, y):
    for i,(name,col) in enumerate(ENERGY):
        card(name+" · "+label, f"SELECT sum({col}*hours)/1000 FROM {source}",
             i,y,"suffix: kWh",2,ENERGY_HINTS[name]+GAPS+" Blank means no data.",COLORS[name])
    card("Coverage · "+label,
         f"SELECT 100*sum(hours)*3600/nullif(extract(epoch FROM {duration}),0) FROM {source}",
         5,y,"percent",1,COVERAGE)


def thresholds(*levels):
    return dict(mode="absolute", steps=[dict(value=n,color=c) for n,c in levels])


ENERGY = [("Solar","pv"),("Home","home"),("Direct","direct"),("Import","bought"),("Export","sold")]
SHARES = [
    ("Self-consumption", "100*sum(direct*hours)/nullif(sum(pv*hours) FILTER(WHERE direct IS NOT NULL),0)"),
    ("Independence", "100*sum(direct*hours)/nullif(sum(home*hours),0)"),
]
RATIOS = ", ".join(f'{expr} AS "{name}"' for name,expr in SHARES)
DAY = "date_trunc('day',t,'Europe/Paris')"
BOUGHT = "CASE WHEN grid IS NOT NULL THEN greatest(0,grid) END"
SOLD = "CASE WHEN grid IS NOT NULL THEN greatest(0,-grid) END"


def overview():
    start(0,"now/d")
    for i,(name,expr) in enumerate([("Solar","pv"),("Home","home"),("Import",BOUGHT),("Export",SOLD)]):
        card(name+" · now","SELECT "+expr+LIVE,i,0,"suffix: W",0,
             "Latest power reading. Goes blank after 3 minutes without an update.",COLORS[name],width=6)
    plot("Power balance · selected range",f"""SELECT {BIN} AS "time",avg(pv) AS "Solar",
          avg(home) AS "Home",avg({BOUGHT}) AS "Import",avg({SOLD}) AS "Export"
          FROM solar WHERE $__timeFilter(ts) GROUP BY 1 ORDER BY 1""",0,4,16,9,
          note="Compare average solar production and home use with power bought from or sent to the grid.")
    graph = plot("Live energy flow", """WITH s AS (SELECT * """+LIVE+""")
        SELECT id,source,target,round(w)::text || ' W' AS mainstat,
          least(10,1+w/350) AS thickness,color
        FROM s CROSS JOIN LATERAL (VALUES
          ('direct','pv','load',direct,'#32C4AA'),
          ('import','grid','load',grid,'#FF9830'),
          ('export','pv','grid',-grid,'#B877D9')
        ) e(id,source,target,w,color) WHERE w>0""",16,4,8,9,"nodeGraph","none",
          note="Arrows show where power is going now. Thicker arrows mean more power.")
    graph["targets"][0]["refId"] = "edges"
    graph["targets"].append(dict(refId="nodes",datasource=DS,rawQuery=True,format="table",
        rawSql="""WITH s AS (SELECT * """+LIVE+""")
        SELECT id,title,round(w)::text || ' W' AS mainstat,color
        FROM s CROSS JOIN LATERAL (VALUES
          ('pv','Solar',pv,'#73BF69'),('load','Home',home,'#5794F2'),
          ('grid',CASE WHEN grid<0 THEN 'Export' WHEN grid>0 THEN 'Import' ELSE 'Grid' END,
          abs(grid),CASE WHEN grid<0 THEN '#B877D9' ELSE '#FF9830' END)
        ) n(id,title,w,color) WHERE w IS NOT NULL"""))
    today = f"solar_samples({TODAY},now())"
    energy_cards("today",today,f"now()-{TODAY}",13)
    for i,(name,expr) in enumerate(SHARES):
        card(name+" · today","SELECT "+expr+" FROM "+today,4+i,17,"percent",1,
             SELF_USE if i==0 else INDEPENDENCE,COLORS[name])
    plot("Daily production · gateway counter",f"""SELECT date_trunc('day',ts,'Europe/Paris') AS "time",
          (max(lifetime_wh)-min(lifetime_wh))/1000 AS "Solar" FROM solar
          WHERE $__timeFilter(ts) GROUP BY 1 HAVING count(lifetime_wh)>1 ORDER BY 1""",
          0,17,16,8,unit="kwatth",digits=2,bars=True,
          note="Daily increase in the gateway meter. Meter resets or missing readings can skew the total.")["timeFrom"]="30d"
    age = card("Last reading","SELECT extract(epoch FROM now()-max(ts))::float8 FROM solar",
               4,21,"s",0,"Time since the last reading was saved.")
    age["fieldConfig"]["defaults"].update(color={"mode":"thresholds"},
        thresholds=thresholds((None,"blue"),(180,"orange"),(300,"red")))
    card("Owner token remaining","SELECT extract(epoch FROM expires-now())/86400 FROM solar_config",
         5,21,"d",0,"Days until your Enphase access token expires. Blank means the expiry date is unknown.")
    save("dashboard.json", board)


def energy():
    start(1,"now-29d/d")
    board["templating"] = {"list":[dict(type="custom",name="period",label="Group by",
        query="day,month,year",current=dict(text="day",value="day"),
        options=[dict(text=v,value=v,selected=v=="day") for v in ("day","month","year")])]}
    period = "date_trunc(${period:sqlstring},t,'Europe/Paris')"
    energy_cards("selected range",SAMPLES,"least(now(),$__timeTo())-$__timeFrom()::timestamptz",0)
    for i,(title,expr,label) in enumerate([("Where production went","sold","Export"),
                                           ("What powered the home","bought","Import")]):
        plot(title,f"""SELECT {period} AS "time",sum(direct*hours)/1000 AS "Direct",
             sum({expr}*hours)/1000 AS "{label}" FROM {SAMPLES} GROUP BY 1 ORDER BY 1""",
             i*12,4,12,8,unit="kwatth",digits=2,bars=True,stack=True,
             note=("Solar power used at home (Direct) or sent to the grid (Export)." if i==0 else
                   "Electricity from your panels (Direct) or the grid (Import).")+GAPS)
    plot("Solar use and independence",f'SELECT {period} AS "time",'+RATIOS+
         f" FROM {SAMPLES} GROUP BY 1 ORDER BY 1",0,12,12,8,unit="percent",digits=1,
         note="Self-consumption is the share of solar production you used. Independence is the share of home use covered by solar.")
    plot("Production versus previous calendar period",f"""WITH totals AS (
         SELECT {period} AS bucket,sum(pv*hours)/1000 AS kwh FROM {SAMPLES} GROUP BY 1)
         SELECT a.bucket AS "time",a.kwh AS "Solar",b.kwh AS "Previous"
         FROM totals a LEFT JOIN totals b ON b.bucket =
         ((a.bucket AT TIME ZONE 'Europe/Paris') - ('1 ' || ${{period:sqlstring}})::interval)
         AT TIME ZONE 'Europe/Paris' ORDER BY 1""",12,12,12,8,unit="kwatth",digits=2,
         note="Compares each day, month or year with the one before it. Only dates in the selected range count.")
    plot("Daily time with surplus",f"""SELECT {DAY} AS "time",
         sum(hours*(sold>=500)::int) AS "≥ 500 W",sum(hours*(sold>=1000)::int) AS "≥ 1 kW",
         sum(hours*(sold>=2000)::int) AS "≥ 2 kW" FROM {SAMPLES} GROUP BY 1 ORDER BY 1""",
         0,20,12,8,unit="h",digits=2,note="Adds up time above each export level, including separate bursts. An hour at 2 kW counts toward all three levels.")
    plot("Typical surplus by hour · Paris",f"""SELECT to_char(t AT TIME ZONE 'Europe/Paris','HH24') AS "Hour",
         sum(sold*hours)/nullif(sum(hours) FILTER(WHERE sold IS NOT NULL),0) AS "Export"
         FROM {SAMPLES} GROUP BY 1 ORDER BY 1""",12,20,12,8,"barchart",color="purple",
         note="Average power sent to the grid at each hour of the day. Higher bars mean more spare solar power.")
    plot("Best one-hour start times · 1 kW appliance",f"""WITH per_hour AS (
         SELECT date_trunc('hour',t,'Europe/Paris') AS hr,
         sum(CASE WHEN sold IS NOT NULL THEN least(sold,1000)*hours END)/1000 AS offset_kwh
         FROM {SAMPLES} GROUP BY 1 HAVING sum(hours) FILTER(WHERE sold IS NOT NULL)>=0.95)
         SELECT to_char(hr AT TIME ZONE 'Europe/Paris','HH24:00') AS "Start",
         count(*) AS "Hours observed",round(avg(offset_kwh)::numeric,3) AS "Extra direct kWh per run",
         round(100*avg(offset_kwh)::numeric,1) AS "Solar share %"
         FROM per_hour GROUP BY 1 ORDER BY avg(offset_kwh) DESC LIMIT 5""",0,28,12,7,"table","none",3,
         "Ranks start times by how much spare solar power could run a 1 kW appliance for an hour. Requires 57 minutes of readings per hour.")
    plot("Data coverage by day",f"""SELECT {DAY} AS "time",
         100*sum(hours)*3600/nullif(extract(epoch FROM least(now(),$__timeTo(),
         (({DAY} AT TIME ZONE 'Europe/Paris')+interval '1 day') AT TIME ZONE 'Europe/Paris')
         -greatest({DAY},$__timeFrom())),0) AS "Coverage" FROM {SAMPLES} GROUP BY 1 ORDER BY 1""",
         12,28,12,7,unit="percent",digits=1,bars=True,color="blue",note=COVERAGE)
    for i,(label,col,hue) in enumerate([("Solar","pv","green"),("Home","home","blue")]):
        cells = ",".join(f"""round((sum({col}*hours) FILTER(WHERE hour={n}) /
            nullif(sum(hours) FILTER(WHERE hour={n} AND {col} IS NOT NULL),0))::numeric) AS "{n:02}" """
            for n in range(24))
        p = plot(label+" · hourly mean watts by day",f"""WITH readings AS (
           SELECT t,{col},hours,extract(hour FROM t AT TIME ZONE 'Europe/Paris') AS hour FROM {SAMPLES})
           SELECT to_char(t AT TIME ZONE 'Europe/Paris','YYYY-MM-DD') AS "Day",{cells}
           FROM readings GROUP BY 1 ORDER BY 1 DESC LIMIT 90""",0,35+i*10,24,10,"table","none",0,
           "Each cell shows average power for one hour in Paris time. Shows the last 90 days with data and combines repeated hours when clocks go back.")
        p["fieldConfig"]["defaults"]["custom"] = {"minWidth":48}
        p["fieldConfig"]["overrides"] = [override("Day",**{"custom.width":115}),
            dict(matcher=dict(id="byType",options="number"),properties=[
                dict(id="custom.cellOptions",value={"type":"color-background","mode":"basic"}),
                dict(id="color",value={"mode":"continuous-"+("GrYlRd" if i else "BlYlGr")}),
                dict(id="min",value=0),dict(id="max",value=3000)])]
    save("energy.json",board)


# Keep the earliest observation of each report. Later polls can repeat the
# timestamp with different cached values. Track collector outages separately.
REPORTS = """WITH polls AS (
    SELECT ts,inverters,details,lag(ts) OVER (ORDER BY ts) AS previous
    FROM solar WHERE ts BETWEEN $__timeFrom()::timestamptz-interval '30 minutes'
                           AND $__timeTo()::timestamptz+interval '30 minutes'
), snapshots AS (
    SELECT *,count(*) FILTER (WHERE ts-previous>interval '3 minutes')
             OVER (ORDER BY ts) AS segment FROM polls
), candidates AS (
    SELECT ts,segment,serial,to_timestamp((info->>'last_report_date')::float8) AS reported,
           (inverters->>serial)::float8 AS watts,(info->>'temperature')::float8 AS temperature
    FROM snapshots CROSS JOIN LATERAL jsonb_each(details) AS d(serial,info)
), reports AS (
    SELECT *,row_number() OVER (PARTITION BY serial,reported ORDER BY ts) AS copy_no
    FROM candidates WHERE reported BETWEEN ts-interval '30 minutes' AND ts+interval '2 minutes'
) """


def report_plot(title, field, y, unit, digits):
    panel = plot(title,REPORTS+f"""SELECT reported AS "time",serial AS metric,{field} AS value
        FROM reports WHERE copy_no=1 AND reported BETWEEN $__timeFrom() AND $__timeTo()
        ORDER BY 1,2""",0,y,24,8 if field=="temperature" else 9,unit=unit,digits=digits,
        note="Each point marks when the inverter reported. A break in the line means reports were more than 30 minutes apart.")
    # Inverters report at different seconds. Bridge interleaved samples only
    # within the freshness window, and break even when all eight stop together.
    panel["fieldConfig"]["defaults"]["custom"].update(
        spanNulls=1800000,insertNulls=1800000,showPoints="auto")


def roof():
    start(2,"now/d")
    for n in range(8):
        p = plot(f"P{n+1:02} · live",f"""SELECT now() AS "time",
             coalesce(performance,-1)::float8 AS value,
             serial || ' · ' || CASE WHEN watts IS NULL THEN 'missing'
             WHEN NOT fresh THEN 'stale' ELSE round(watts)::text || ' W' END AS metric
             FROM solar_live WHERE slot={n+1}""",n%4*6,n//4*5,6,5,"stat","percent",0,
             "100% means this panel matches the median output of panels that reported in the last 30 minutes. Comparison pauses below 240 W total or 30 W median.",
             series=True)
        p["options"].update(textMode="value_and_name",colorMode="background",backgroundDisplayMode="gradient")
        p["fieldConfig"]["defaults"].update(color={"mode":"thresholds"},
            thresholds=thresholds((None,"dark-blue"),(0,"red"),(70,"orange"),(85,"green")),
            mappings=[dict(type="value",options={"-1":{"text":"—","index":0}})])
    plot("Inverter reports · latest snapshot","""SELECT slot AS "Position",serial AS "Serial",
         CASE WHEN watts IS NULL THEN 'Missing' WHEN NOT fresh THEN 'Stale'
         WHEN performance IS NULL THEN 'Low light' ELSE 'Reporting' END AS "Status",
         CASE WHEN fresh THEN round(watts) END AS "Current W",
         round(watts) AS "Last W",round(performance) AS "Median %",
         round(extract(epoch FROM now()-reported)/60,1) AS "Age min",
         CASE WHEN fresh THEN info->>'temperature' END AS "°C", CASE WHEN fresh THEN info->>'dc_voltage' END AS "DC V",
         CASE WHEN fresh THEN info->>'dc_current' END AS "DC A",
         CASE WHEN fresh THEN info->>'ac_voltage' END AS "AC V", CASE WHEN fresh THEN info->>'ac_current' END AS "AC A",
         CASE WHEN fresh THEN info->>'ac_frequency' END AS "Hz",
         info->>'energy_today' AS "Today (raw)",info->>'lifetime_energy' AS "Lifetime (raw)"
         FROM solar_live ORDER BY slot""",0,10,24,9,"table","none",1,
         "Live readings disappear after 30 minutes. Last W and counters can show older readings. Your gateway may leave some fields blank.")
    report_plot("Last reported power by serial","watts",19,"watt",0)
    # Integrate only completed report intervals, clipped to the selected
    # range and split at local midnight. Never carry the final report forward.
    daily = REPORTS+""", pairs AS (
        SELECT serial,watts,reported,lead(reported) OVER w AS finish,
               segment,lead(segment) OVER w AS next_segment
        FROM reports WHERE copy_no=1
        WINDOW w AS (PARTITION BY serial ORDER BY reported)
    ), spans AS (
        SELECT serial,watts,greatest(reported,$__timeFrom()) AS a,
               least(finish,$__timeTo(),now()) AS b
        FROM pairs WHERE finish-reported<=interval '30 minutes'
          AND segment=next_segment AND watts IS NOT NULL
    ), slices AS (
        SELECT serial,watts,a,b,date_trunc('day',a,'Europe/Paris') AS day,
               date_trunc('day',b,'Europe/Paris') AS last_day
        FROM spans WHERE a<b
    ), portions AS (
        SELECT serial,watts,day,(CASE WHEN day=last_day THEN b ELSE last_day END)-a AS elapsed
        FROM slices
        UNION ALL
        SELECT serial,watts,last_day,b-last_day FROM slices WHERE day<last_day AND b>last_day
    ), totals AS (
        SELECT day,serial,sum(watts*extract(epoch FROM elapsed))/3600000 AS kwh
        FROM portions GROUP BY day,serial
    ) """
    plot("Estimated daily production by inverter",daily+
         'SELECT day AS "time",serial AS metric,kwh AS value FROM totals ORDER BY 1,2',
         0,28,12,8,unit="kwatth",digits=2,note="Estimates energy between inverter reports up to 30 minutes apart. Skips gaps longer than 3 minutes in data collection.",
         bars=True,stack=True)["timeFrom"]="14d"
    plot("Daily yield relative to median",daily+""" ,med AS (
         SELECT day,percentile_cont(0.5) WITHIN GROUP (ORDER BY kwh) AS typical
         FROM totals GROUP BY day HAVING count(*)>=4)
         SELECT day AS "time",serial AS metric,100*kwh/nullif(typical,0) AS value
         FROM totals JOIN med USING(day) ORDER BY 1,2""",12,28,12,8,unit="percent",
         note="100% matches the median panel output for that day. Shade, panel direction or missing readings can lower the score.")["timeFrom"]="14d"
    report_plot("Inverter temperatures · where available","temperature",36,"celsius",1)
    save("panels.json",board)


def alerts():
    rules = []
    def rule(uid,title,sql,delay,summary,receiver=None):
        data = [dict(refId="A",relativeTimeRange={"from":600,"to":0},datasourceUid=DS["uid"],
                     model=dict(refId="A",datasource=DS,rawQuery=True,rawSql=sql,
                                format="table",intervalMs=1000,maxDataPoints=43200)),
                dict(refId="B",relativeTimeRange={"from":0,"to":0},datasourceUid="__expr__",
                     model=dict(refId="B",type="threshold",expression="A",
                                datasource={"type":"__expr__","uid":"__expr__"},
                                conditions=[dict(evaluator=dict(type="gt",params=[0]),
                                operator=dict(type="and"),query=dict(params=["B"]),
                                reducer=dict(type="last",params=[]),type="query")]))]
        rules.append(dict(uid="solar-"+uid,title=title,condition="B",data=data,
                          noDataState="OK",execErrState="Error",annotations=dict(summary=summary),
                          labels=dict(system="enphase"),**{"for":delay}))
        if receiver:
            rules[-1]["notification_settings"] = {"receiver":receiver}
    rule("offline","No gateway samples",
         "SELECT (NOT EXISTS(SELECT 1 FROM solar WHERE ts>now()-interval '5 minutes'))::int AS value",
         "0s","No samples in five minutes. Check collector, gateway connectivity and authentication.")
    # Reuse the provisioned UID so upgrades replace the old 24-hour rule.
    rule("low-production","All microinverters stopped reporting",
         """SELECT CASE WHEN count(DISTINCT serial)=8
                     AND min(ts)>now()-interval '3 minutes'
                     AND max(pv)<10 AND count(*) FILTER (WHERE fresh)=0
                     AND extract(hour FROM now() AT TIME ZONE 'Europe/Paris') BETWEEN 10 AND 15
                   THEN 1 ELSE 0 END AS value
            FROM solar_live""",
         "30m","All eight microinverters lack fresh reports and solar output has stayed below 10 W for 30 minutes. Check the Q Relay and gateway events.",
         receiver="marois_solar_all")
    rule("reports","Inverter report missing",
         """SELECT serial, (pv>=240 AND ts>now()-interval '3 minutes' AND NOT fresh)::int AS value
         FROM solar_live""","5m","Check inverter {{ $labels.serial }}. No fresh report during production.")
    rule("token","Enphase token expires within 30 days",
         "SELECT coalesce(expires<now()+interval '30 days',false)::int AS value FROM solar_config",
         "0s","Renew the Enphase owner token and redeploy the collector.")
    save("provisioning/alerting/solar.json",dict(apiVersion=1,
        deleteRules=[dict(orgId=1,uid=uid) for uid in ("solar-meter","solar-yield")],groups=[
        dict(orgId=1,name="Solar monitoring",folder="Enphase",interval="1m",rules=rules)]))


if __name__ == "__main__":
    overview()
    energy()
    roof()
    from financial_dashboard import financial
    start(3, "now-1y/M")
    financial(board, card, plot, override)
    save("financial.json", board)
    alerts()
