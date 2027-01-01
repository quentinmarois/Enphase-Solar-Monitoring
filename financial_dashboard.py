"""Grafana panels for the Financial page."""
EUR = "currencyEUR"
KWH = "suffix: kWh"
MONEY = "solar_money(${pricing:sqlstring})"
SCOPE = f" FROM {MONEY} WHERE ts >= $__timeFrom() AND ts < $__timeTo()"
PERIOD = "date_trunc(${grouping:sqlstring},day::timestamp)"
NOTE = ("Paris time. Monthly estimates spread over calendar days through 2026, then "
        "hourly totals. Range includes buckets starting inside it. Imports start 4 Oct 2022. "
        "Early self-use is unreliable. Missing samples are excluded. No fixed charges.")
# Compare the confirmed outage month to the same month in prior complete years.
LOSS = f"""WITH december AS (
 SELECT extract(year from day) AS yr,sum(pv) AS production,sum(benefit) AS value_eur
 FROM {MONEY} WHERE extract(month from day)=12 AND day<'2027-01-01' GROUP BY 1
), loss AS (
 SELECT greatest(0,avg(p.production)-d.production) AS missing,
        greatest(0,avg(p.production)-d.production)*d.value_eur/nullif(d.production,0) AS adjustment
 FROM december d JOIN december p ON p.yr<d.yr WHERE d.yr=2026
 GROUP BY d.production,d.value_eur
)"""
FORECAST = LOSS + f""", monthly AS (
 SELECT date_trunc('month',day::timestamp)::date AS m,sum(benefit) AS amount
 FROM {MONEY} GROUP BY 1
), annual AS (
 SELECT extract(year from m) AS yr,sum(amount) AS total FROM monthly
 WHERE m>=date '2023-01-01' AND m<date_trunc('year',now() AT TIME ZONE 'Europe/Paris')
 GROUP BY 1 HAVING count(amount)=12
), forecast AS (
 SELECT 7182.50 AS investment,(SELECT sum(amount) FROM monthly) AS earned,
        (SELECT avg(total + CASE WHEN yr=2026 AND ${{projection:sqlstring}}='adjusted'
                    THEN adjustment ELSE 0 END) FROM annual CROSS JOIN loss) AS pace,
        (now() AT TIME ZONE 'Europe/Paris')::date AS today
), path AS (
 SELECT m,sum(amount) OVER (ORDER BY m) AS cumulative FROM monthly
), result AS (
 SELECT *, CASE WHEN earned>=investment THEN (SELECT min(m) FROM path WHERE cumulative>=investment)
        WHEN pace>0 THEN today+ceil((investment-earned)*365.2425/pace)::int END AS payoff
 FROM forecast
) """
FORECAST_NOTE = ("Lifetime at selected prices. Through 2026 rates are estimates unless corrected. "
                 "Self-use before 4 October 2022 is unreliable. No subsidy or maintenance assumed. Forecast uses the "
                 "mean benefit of past calendar years from 2023 with all 12 months represented. "
                 "Adjusted adds the estimated December 2026 shortfall only to the forecast pace. "
                 "Weather, future prices and incomplete months affect this estimate.")


def financial(board, card, plot, override):
    board["refresh"] = "15m"
    board["description"] = NOTE
    variables = []
    for name, label, values in [("pricing","Prices",["historical","current"]),
                                 ("grouping","Group by",["month","year"]),
                                 ("projection","Forecast",["actual","adjusted"])]:
        variables.append(dict(type="custom",name=name,label=label,query=",".join(values),
            current=dict(text=values[0],value=values[0]),
            options=[dict(text=v,value=v,selected=v==values[0]) for v in values]))
    board["templating"] = {"list":variables}

    def bars(title, query, x, y, stacked=False, unit=EUR, note=NOTE):
        p = plot(title,query,x,y,12,9,"barchart",unit,2,note)
        p["options"].update(stacking="normal" if stacked else "none",orientation="vertical",
                            tooltip=dict(mode="multi"),showValue="auto")
        return p

    def section(title,y):
        board["panels"].append(dict(id=len(board["panels"])+1,type="row",title=title,
            collapsed=False,gridPos=dict(x=0,y=y,w=24,h=1),panels=[],targets=[]))

    for i,(name,expr,color) in enumerate([
        ("Investment","investment","blue"),("Lifetime benefit","earned","green"),
        ("Remaining","greatest(investment-earned,0)","orange"),
        ("Recovered","earned*100/investment","teal"),("Annual pace","pace","blue"),
        ("Break-even","extract(epoch FROM payoff::timestamp)*1000","green")]):
        unit = {3:"percent",5:"time:YYYY-MM"}.get(i,EUR)
        source = FORECAST if i>=4 else f"WITH result AS (SELECT 7182.50 AS investment,sum(benefit) AS earned FROM {MONEY}) "
        card(name,source+"SELECT "+expr+" FROM result",i,0,unit,2,FORECAST_NOTE,color)

    # Categorical axis keeps future dates visible independently of Grafana's time picker.
    chart = plot("Investment recovery · lifetime and forecast",FORECAST+"""
        , points AS (
          SELECT m AS dt,cumulative AS actual,NULL::float8 AS projected FROM path
          UNION ALL SELECT today,earned,NULL FROM result
          UNION ALL SELECT d::date,NULL,earned+pace*(d::date-today)/365.2425
            FROM result CROSS JOIN LATERAL generate_series(today::timestamp+interval '1 month',
                 least(payoff,today+36525)::timestamp,interval '1 month') d
            WHERE payoff>today
          UNION ALL SELECT payoff,NULL,investment FROM result WHERE payoff>today
        )
        SELECT to_char(dt,'YYYY-MM-DD') AS "Date",max(actual) AS "Benefit",
          max(projected) AS "Forecast" FROM points GROUP BY dt ORDER BY dt""",
        0,4,24,10,"barchart",EUR,2,FORECAST_NOTE)
    chart["options"].update(showValue="never",groupWidth=1,barWidth=1,xTickLabelSpacing=200,stacking="normal",
                            tooltip=dict(mode="multi"))
    chart["fieldConfig"]["defaults"].update(
        custom=dict(thresholdsStyle=dict(mode="line+area")),
        thresholds=dict(mode="absolute",steps=[dict(value=None,color="transparent"),dict(value=7182.50,color="orange")]))
    chart["fieldConfig"]["overrides"] = [
        override("Benefit",color=dict(mode="fixed",fixedColor="green")),
        override("Forecast",color=dict(mode="fixed",fixedColor="light-blue"))]

    section("Selected period · energy charges only",14)
    base = "sum(baseline) FILTER (WHERE bought IS NOT NULL)"
    covered = "sum(benefit) FILTER (WHERE bought IS NOT NULL)"
    for i,(name,expr) in enumerate([("Avoided purchases","sum(savings)"),("Export revenue","sum(revenue)"),
        ("Total benefit","sum(benefit)"),("Without solar",base),("Net cost",base+"-"+covered),
        ("Cost reduction",f"100*{covered}/nullif({base},0)")]):
        card(name,"SELECT "+expr+SCOPE,i,15,"percent" if i==5 else EUR,2,
             NOTE+" Bill comparisons only include rows with import data.","green" if i<3 else "blue")
    for x,fmt,title in [(0,"YYYY-MM","Monthly"),(12,"YYYY","Annual")]:
        bars(title+" benefits",f"""SELECT to_char(day,'{fmt}') AS "Period",
            sum(savings) AS "Avoided purchases",sum(revenue) AS "Exports" {SCOPE}
            GROUP BY 1 ORDER BY 1""",x,19,True)
    label = f"to_char({PERIOD},CASE WHEN ${{grouping:sqlstring}}='year' THEN 'YYYY' ELSE 'YYYY-MM' END)"
    bars("Energy costs",f"""SELECT {label} AS "Period",sum(baseline) AS "Without solar",
         sum(baseline-benefit) AS "With solar" {SCOPE} AND bought IS NOT NULL GROUP BY 1 ORDER BY 1""",0,28)
    plot("Monthly benefit by year",f"""SELECT to_char(day,'YYYY') AS "Year",
        """+",".join(f'sum(benefit) FILTER (WHERE extract(month FROM day)={n}) AS "{m}"'
        for n,m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),1))+
        SCOPE+" GROUP BY 1 ORDER BY 1",12,28,12,9,"table",EUR,2,NOTE)

    section("Self-consumption and load shifting",37)
    potential = "Upper bound if every exported kWh could replace imports at the same rates. Excludes storage costs."
    for i,(title,expr,unit) in enumerate([("Direct use","sum(direct)",KWH),("Exported","sum(sold)",KWH),
        ("Self-consumption","100*sum(direct)/nullif(sum(pv) FILTER (WHERE direct IS NOT NULL),0)","percent"),
        ("Potential extra savings","sum(potential)",EUR)]):
        card(title,"SELECT "+expr+SCOPE,i,38,unit,2,potential if i==3 else NOTE,width=6)
    bars("Monthly load shifting potential",f"""SELECT to_char(day,'YYYY-MM') AS "Month",
        sum(potential) AS "Potential" {SCOPE} GROUP BY 1 ORDER BY 1""",0,42,note=potential)
    bars("Benefit by Paris hour · since 2027",f"""SELECT to_char(ts AT TIME ZONE 'Europe/Paris','HH24:00') AS "Hour",
        sum(benefit) AS "Benefit",sum(potential) AS "Additional potential" {SCOPE}
        AND day>='2027-01-01' GROUP BY 1 ORDER BY 1""",12,42,note=potential)
    ratio = bars("Monthly self-consumption",f"""SELECT to_char(day,'YYYY-MM') AS "Month",
        100*sum(direct)/nullif(sum(pv) FILTER (WHERE direct IS NOT NULL),0) AS "Direct share"
        {SCOPE} GROUP BY 1 ORDER BY 1""",0,51,unit="percent")
    ratio["gridPos"]["w"] = 24
    section("Production loss · outage reported 6 December 2026",60)
    for i,(name,expr,unit) in enumerate([("Prior December average","avg(production) FILTER (WHERE yr<2026)",KWH),
        ("December 2026","max(production) FILTER (WHERE yr=2026)",KWH),
        ("Estimated shortfall","max(missing)",KWH),("Estimated lost benefit","max(adjustment)",EUR)]):
        card(name,LOSS+" SELECT "+expr+" FROM december CROSS JOIN loss",i,61,unit,2,
             "Full-month comparison valued at December 2026 benefit per kWh. Weather can also affect the difference. Repair date unknown.",
             "orange",6)
    section("Financial report and measurement quality",65)
    report = plot("Selected period · financial report",f"""SELECT {label} AS "Period",
        sum(pv) AS "Solar kWh",sum(bought) AS "Import kWh",sum(sold) AS "Export kWh",
        100*sum(direct)/nullif(sum(pv) FILTER (WHERE direct IS NOT NULL),0) AS "Direct %",
        sum(savings) AS "Savings",sum(revenue) AS "Revenue",sum(benefit) AS "Benefit",
        sum(sum(benefit)) OVER (ORDER BY {label}) AS "Running total",
        CASE WHEN bool_or(estimated) THEN 'Estimated' ELSE 'Confirmed' END AS "Rates",
        CASE WHEN min(day)<'2022-11-01' THEN 'Incomplete metering'
             WHEN min(day)<'2027-01-01' THEN 'Monthly estimate' ELSE 'Hourly samples' END AS "Source",
        sum(metered_hours) AS "Metered h" {SCOPE} GROUP BY 1 ORDER BY 1 DESC""",
        0,66,24,11,"table",EUR,2,NOTE+" Running total starts at the selected range.")
    report["fieldConfig"]["overrides"] = [override(k,unit="none") for k in
        ("Solar kWh","Import kWh","Export kWh","Direct %","Metered h")]
    plot("Tariff history · €/kWh", """SELECT effective::text AS "From",direction AS "Direction",
         price::float8 AS "€/kWh",status AS "Status" FROM solar_tariff ORDER BY effective DESC,direction""",
         0,77,12,8,"table","none",5,"Edit collector/tariffs.csv and recreate the collector.")
    plot("Linky reconciliation · cumulative kWh",f"""SELECT reading::text AS "As of",injection AS "Linky",
         sum(sold) AS "Enphase",sum(sold)-injection AS "Difference"
         FROM solar_linky LEFT JOIN {MONEY} ON day<reading GROUP BY reading,injection ORDER BY reading DESC""",
         12,77,12,8,"table","none",1,"Assumes the same starting index. Readings are compared at local midnight. No adjustment to revenue.")

    panels = board["panels"]
    # Grafana otherwise applies the panel's currency formatter to numeric-looking text.
    for panel in panels:
        for target in panel["targets"]:
            for label in ("Year", "Period"):
                if f'AS "{label}"' in target["rawSql"]:
                    panel["fieldConfig"]["overrides"].append(override(label, unit="string"))
    sections = [p for p in panels if p["type"]=="row"][1:]
    for offset,row in reversed(list(enumerate(sections))):
        start = panels.index(row)+1
        end = next((i for i in range(start,len(panels)) if panels[i]["type"]=="row"),len(panels))
        row.update(collapsed=True,panels=panels[start:end])
        row["gridPos"]["y"] = 37+offset
        del panels[start:end]
