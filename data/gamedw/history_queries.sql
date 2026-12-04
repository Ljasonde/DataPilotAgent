-- H001
INSERT INTO dwd_user_profile
SELECT user_id, reg_day, server_id, os, ab_group FROM ods_user_register_log;

-- H002
INSERT INTO dwd_user_daily_login
SELECT user_id, day, COUNT(*) AS sessions, SUM(minutes) AS minutes
FROM ods_user_login_log GROUP BY user_id, day;

-- H003
INSERT INTO dwd_payment_detail
WITH refunds AS (
  SELECT order_id, SUM(refund) AS refunded FROM ods_refund_log GROUP BY order_id
)
SELECT p.order_id, p.user_id, p.day, p.amount, COALESCE(r.refunded,0) AS refund,
       CASE WHEN p.pay_status='SUCCESS' THEN p.amount-COALESCE(r.refunded,0) ELSE 0 END AS net,
       CASE WHEN p.pay_status='FAILED' THEN 'FAILED' WHEN r.refunded=p.amount THEN 'REFUNDED'
            WHEN r.refunded>0 THEN 'PARTIAL' ELSE 'PAID' END AS status
FROM ods_payment_order_log p LEFT JOIN refunds r ON p.order_id=r.order_id;

-- H004
INSERT INTO dwd_item_consume_detail
SELECT flow_id, user_id, day, item, -qty AS consumed FROM ods_item_flow_log WHERE qty<0;

-- H005
INSERT INTO dwd_guild_member_snapshot
WITH sundays AS (
  SELECT DISTINCT day FROM ods_server_heartbeat_log WHERE strftime('%w',day)='0'
)
SELECT s.day, g.guild_id, g.user_id FROM sundays s
JOIN ods_guild_event_log g ON g.day<=s.day;

-- H006
INSERT INTO dwd_channel_attribution
WITH touches AS (
  SELECT u.user_id, c.channel, c.click_id,
         ROW_NUMBER() OVER(PARTITION BY u.user_id ORDER BY c.day DESC,c.click_id DESC) AS seq
  FROM dwd_user_profile u LEFT JOIN ods_ad_click_log c
    ON c.user_id=u.user_id AND c.day<=u.reg_day
)
SELECT user_id, COALESCE(channel,'organic') AS channel, click_id FROM touches WHERE seq=1;

-- H007
INSERT INTO dws_user_daily_metrics
WITH payments AS (
  SELECT user_id, day, MAX(CASE WHEN status<>'FAILED' THEN 1 ELSE 0 END) AS paid,
         SUM(CASE WHEN status<>'FAILED' THEN amount ELSE 0 END) AS gross, SUM(net) AS net
  FROM dwd_payment_detail GROUP BY user_id, day
)
SELECT l.user_id, l.day, l.minutes, COALESCE(p.paid,0) AS paid,
       COALESCE(p.gross,0) AS gross, COALESCE(p.net,0) AS net
FROM dwd_user_daily_login l LEFT JOIN payments p ON p.user_id=l.user_id AND p.day=l.day;

-- H008
INSERT INTO dws_channel_daily_roi
WITH revenue AS (
  SELECT m.day, a.channel, SUM(m.net) AS net FROM dws_user_daily_metrics m
  JOIN dwd_channel_attribution a ON m.user_id=a.user_id GROUP BY m.day,a.channel
), spend AS (
  SELECT day, channel, SUM(cost) AS cost FROM ods_ad_click_log GROUP BY day,channel
), keys AS (SELECT day,channel FROM revenue UNION SELECT day,channel FROM spend)
SELECT k.day, k.channel, COALESCE(r.net,0) AS net, COALESCE(s.cost,0) AS cost
FROM keys k LEFT JOIN revenue r ON k.day=r.day AND k.channel=r.channel
LEFT JOIN spend s ON k.day=s.day AND k.channel=s.channel;

-- H009
INSERT INTO dws_item_daily_economy
SELECT day,item,SUM(MAX(qty,0)) AS produced,SUM(MAX(-qty,0)) AS consumed,SUM(qty) AS balance
FROM ods_item_flow_log GROUP BY day,item;

-- H010
INSERT INTO dws_guild_weekly_rank
SELECT s.day,s.guild_id,COUNT(DISTINCT s.user_id) AS members,COALESCE(SUM(p.score),0) AS score
FROM dwd_guild_member_snapshot s JOIN ods_guild_event_log g ON s.user_id=g.user_id
LEFT JOIN dwd_pvp_match_detail p ON s.user_id=p.user_id AND p.day>=g.day AND p.mode='公会战'
  AND p.day BETWEEN date(s.day,'-6 days') AND s.day GROUP BY s.day,s.guild_id;

-- H011
INSERT INTO dws_server_daily_health
SELECT day,server_id,MAX(online) AS peak,COUNT(*) AS samples,SUM(is_up) AS healthy,
       AVG(latency_ms) AS avg_ms FROM ods_server_heartbeat_log GROUP BY day,server_id;

-- H012
INSERT INTO dws_activity_funnel_daily
SELECT day,activity,COUNT(DISTINCT user_id) AS exposed,
       COUNT(DISTINCT CASE WHEN joined=1 THEN user_id END) AS participants,
       COUNT(DISTINCT CASE WHEN completed=1 THEN user_id END) AS finishers
FROM dwd_activity_participate GROUP BY day,activity;

-- H013
INSERT INTO dws_abtest_exposure_daily
SELECT u.reg_day AS day,u.ab_group,COUNT(*) AS exposed,SUM(m.paid) AS payers,SUM(m.gross) AS gross
FROM dwd_user_profile u JOIN dws_user_daily_metrics m ON u.user_id=m.user_id AND m.day=u.reg_day
GROUP BY u.reg_day,u.ab_group;

-- H014
INSERT INTO dws_retention_cohort_base
WITH horizon AS (SELECT MAX(day) AS cutoff FROM ods_server_heartbeat_log)
SELECT u.reg_day,COUNT(*) AS installs,
  CASE WHEN date(u.reg_day,'+1 day')<=h.cutoff THEN COUNT(l1.user_id) END AS d1,
  CASE WHEN date(u.reg_day,'+7 days')<=h.cutoff THEN COUNT(l7.user_id) END AS d7
FROM dwd_user_profile u CROSS JOIN horizon h
LEFT JOIN dwd_user_daily_login l1 ON u.user_id=l1.user_id AND l1.day=date(u.reg_day,'+1 day')
LEFT JOIN dwd_user_daily_login l7 ON u.user_id=l7.user_id AND l7.day=date(u.reg_day,'+7 days')
GROUP BY u.reg_day,h.cutoff;

-- H015
INSERT INTO ads_kpi_daily_overview
SELECT day,COUNT(*) AS dau,SUM(paid) AS payers,SUM(gross) AS gross,SUM(net) AS net
FROM dws_user_daily_metrics GROUP BY day;

-- H016
INSERT INTO ads_channel_ltv_report
WITH horizon AS (SELECT MAX(day) AS cutoff FROM ods_server_heartbeat_log)
SELECT u.reg_day,a.channel,COUNT(DISTINCT u.user_id) AS installs,SUM(m.net) AS net7
FROM dwd_user_profile u JOIN dwd_channel_attribution a ON a.user_id=u.user_id
JOIN dws_user_daily_metrics m ON m.user_id=u.user_id
  AND m.day BETWEEN u.reg_day AND date(u.reg_day,'+6 days')
CROSS JOIN horizon h WHERE date(u.reg_day,'+6 days')<=h.cutoff GROUP BY u.reg_day,a.channel;

-- H017
INSERT INTO ads_whale_churn_alert
WITH horizon AS (SELECT MAX(day) AS cutoff FROM ods_server_heartbeat_log),
totals AS (SELECT user_id,MAX(day) AS last_day,SUM(net) AS net FROM dws_user_daily_metrics GROUP BY user_id)
SELECT t.user_id,t.last_day,CAST(julianday(h.cutoff)-julianday(t.last_day) AS INT) AS idle_days,t.net
FROM totals t CROSS JOIN horizon h WHERE t.net>=300 AND julianday(h.cutoff)-julianday(t.last_day)>=3;

-- H018
INSERT INTO ads_economy_inflation_daily
SELECT day,item,balance,1.0*produced/NULLIF(consumed,0) AS supply_ratio FROM dws_item_daily_economy;

-- H019
INSERT INTO ads_abtest_lift_summary
WITH arms AS (SELECT ab_group,SUM(exposed) AS exposed,SUM(payers) AS payers,
  1.0*SUM(payers)/SUM(exposed) AS rate FROM dws_abtest_exposure_daily GROUP BY ab_group)
SELECT a.ab_group,a.exposed,a.payers,a.rate,a.rate/NULLIF(b.rate,0)-1 AS lift
FROM arms a CROSS JOIN arms b WHERE b.ab_group='A';

-- H020
INSERT INTO ads_server_capacity_report
SELECT server_id,MAX(peak) AS peak,24 AS capacity,SUM(CASE WHEN peak>24 THEN 1 ELSE 0 END) AS overload_days
FROM dws_server_daily_health GROUP BY server_id;

-- H021
SELECT u.os,l.day,AVG(l.minutes) AS avg_minutes FROM dwd_user_daily_login l
       JOIN dwd_user_profile u ON u.user_id=l.user_id GROUP BY u.os,l.day;

-- H022
SELECT a.channel,u.server_id,COUNT(*) AS installs FROM dwd_channel_attribution a
       JOIN dwd_user_profile u ON a.user_id=u.user_id GROUP BY a.channel,u.server_id;

-- H023
SELECT t.category,u.os,AVG(t.hours) AS avg_hours FROM dwd_cs_ticket_detail t
       JOIN dwd_user_profile u ON t.user_id=u.user_id WHERE t.resolved=1 GROUP BY t.category,u.os;

-- H024
SELECT c.channel,p.status,COUNT(*) AS orders FROM dwd_payment_detail p
       JOIN dwd_channel_attribution c ON p.user_id=c.user_id GROUP BY c.channel,p.status;

-- H025
SELECT g.guild_id,u.server_id,COUNT(*) AS recruits FROM ods_guild_event_log g
       JOIN dwd_user_profile u ON g.user_id=u.user_id GROUP BY g.guild_id,u.server_id;

-- H026
SELECT a.activity,u.os,SUM(a.joined) AS signups FROM dwd_activity_participate a
       JOIN dwd_user_profile u ON a.user_id=u.user_id GROUP BY a.activity,u.os;

-- H027
SELECT u.ab_group,q.quest,AVG(q.reward) AS avg_reward FROM dwd_quest_complete_detail q
       JOIN dwd_user_profile u ON q.user_id=u.user_id GROUP BY u.ab_group,q.quest;

-- H028
SELECT c.channel,m.day,AVG(m.minutes) AS avg_minutes FROM dws_user_daily_metrics m
       JOIN dwd_channel_attribution c ON c.user_id=m.user_id GROUP BY c.channel,m.day;

-- H029
SELECT u.os,p.day,SUM(p.refund) AS refunded FROM dwd_payment_detail p
       JOIN dwd_user_profile u ON u.user_id=p.user_id GROUP BY u.os,p.day;

-- H030
SELECT q.quest,a.channel,COUNT(*) AS completions FROM dwd_quest_complete_detail q
       JOIN dwd_channel_attribution a ON q.user_id=a.user_id GROUP BY q.quest,a.channel;

-- H031
SELECT p.day,u.server_id,AVG(p.won) AS win_rate FROM dwd_pvp_match_detail p
       JOIN dwd_user_profile u ON p.user_id=u.user_id GROUP BY p.day,u.server_id;

-- H032
SELECT a.channel,i.item,SUM(i.consumed) AS spent FROM dwd_item_consume_detail i
       JOIN dwd_channel_attribution a ON i.user_id=a.user_id GROUP BY a.channel,i.item;

-- H033
SELECT a.channel,w.idle_days,COUNT(*) AS alerts FROM ads_whale_churn_alert w
       JOIN dwd_channel_attribution a ON a.user_id=w.user_id GROUP BY a.channel,w.idle_days;

-- H034
SELECT p.pay_status,r.day,SUM(r.refund) AS cash_out FROM ods_refund_log r
       JOIN ods_payment_order_log p ON p.order_id=r.order_id GROUP BY p.pay_status,r.day;

-- H035
WITH newcomers AS (SELECT user_id,reg_day FROM dwd_user_profile)
       SELECT n.reg_day,COUNT(DISTINCT p.user_id) AS first_day_buyers FROM newcomers n
       JOIN dwd_payment_detail p ON n.user_id=p.user_id AND n.reg_day=p.day
       WHERE p.status<>'FAILED' GROUP BY n.reg_day;

-- H036
SELECT a.activity,l.day,AVG(l.minutes) AS engagement FROM dwd_activity_participate a
       JOIN dwd_user_daily_login l ON a.user_id=l.user_id AND a.day=l.day WHERE a.completed=1 GROUP BY a.activity,l.day;

-- H037
SELECT h.day,COUNT(*) AS servers_at_risk FROM dws_server_daily_health h
       JOIN ads_server_capacity_report c ON c.server_id=h.server_id
       WHERE h.peak>c.capacity AND h.healthy<h.samples GROUP BY h.day;

-- H038
SELECT d.item,COUNT(*) AS expansive_days FROM dws_item_daily_economy d
       JOIN ads_economy_inflation_daily i ON d.item=i.item AND d.day=i.day
       WHERE i.supply_ratio>1 AND d.produced>50 GROUP BY d.item;

-- H039
SELECT s.guild_id,COUNT(DISTINCT t.user_id) AS requesters FROM dwd_guild_member_snapshot s
       JOIN dwd_cs_ticket_detail t ON s.user_id=t.user_id AND s.day=t.day GROUP BY s.guild_id;

-- H040
SELECT u.ab_group,a.channel,AVG(m.net) AS launch_arpu FROM dwd_user_profile u
       JOIN dwd_channel_attribution a ON a.user_id=u.user_id
       JOIN dws_user_daily_metrics m ON m.user_id=u.user_id AND m.day=u.reg_day GROUP BY u.ab_group,a.channel;
