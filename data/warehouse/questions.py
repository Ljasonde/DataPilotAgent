"""Authored evaluation questions. Only the data builder and offline evaluation need this module."""

L1 = [
    ("各操作系统各有多少注册玩家？", "分组", "SELECT os, COUNT(*) FROM ods_user_register_log GROUP BY os"),
    ("哪三个自然日的登录会话最多？并列时先列较早日期，给出日期和会话数。", "排序",
     "SELECT day,COUNT(*) AS n FROM ods_user_login_log GROUP BY day ORDER BY n DESC,day LIMIT 3"),
    ("各充值面额的支付失败订单各有多少笔？", "支付", "SELECT amount,COUNT(*) FROM ods_payment_order_log WHERE pay_status='FAILED' GROUP BY amount"),
    ("按退款发生月统计实际退回金额。", "退款", "SELECT substr(day,1,7),SUM(refund) FROM ods_refund_log GROUP BY substr(day,1,7)"),
    ("各道具有多少玩家至少消耗过一次？", "去重", "SELECT item,COUNT(DISTINCT user_id) FROM dwd_item_consume_detail GROUP BY item"),
    ("2025年3月16日周日结算时，各公会有多少在会成员？", "公会 快照", "SELECT guild_id,COUNT(*) FROM dwd_guild_member_snapshot WHERE day='2025-03-16' GROUP BY guild_id"),
    ("各付费渠道每次点击平均花费多少元？", "投放", "SELECT channel,AVG(cost) FROM ods_ad_click_log GROUP BY channel"),
    ("分服务器统计不可用的心跳采样点数，包含未宕机的服。", "运维", "SELECT server_id,SUM(1-is_up) FROM ods_server_heartbeat_log GROUP BY server_id"),
    ("每个实验桶最早在哪一天出现注册首日付费的新玩家？", "实验 新客", "SELECT ab_group,MIN(day) FROM dws_abtest_exposure_daily WHERE payers>0 GROUP BY ab_group"),
    ("有多少个玩家日至少登录两次且累计在线超过一小时？", "活跃", "SELECT COUNT(*) FROM dwd_user_daily_login WHERE sessions>=2 AND minutes>60"),
    ("每类任务总共发了多少奖励？", "任务", "SELECT quest,SUM(reward) FROM dwd_quest_complete_detail GROUP BY quest"),
    ("胜局和败局的平均竞技积分分别是多少？", "竞技", "SELECT won,AVG(score) FROM dwd_pvp_match_detail GROUP BY won"),
    ("按末次触点归因后的每个渠道各有多少注册玩家？", "归因", "SELECT channel,COUNT(*) FROM dwd_channel_attribution GROUP BY channel"),
    ("至少有一次报名后未完成该次活动的玩家总共有多少人？", "去重", "SELECT COUNT(DISTINCT user_id) FROM dwd_activity_participate WHERE joined=1 AND completed=0"),
    ("各客服类别分别有多少张尚未解决的工单？", "客服", "SELECT category,SUM(1-resolved) FROM dwd_cs_ticket_detail GROUP BY category"),
    ("青龙服的单日峰值在线最高达到多少人？", "运维", "SELECT MAX(peak) FROM dws_server_daily_health WHERE server_id='青龙'"),
    ("按自然月从道具变动流水统计所有道具合计净投放数量。", "经济", "SELECT substr(day,1,7),SUM(qty) FROM ods_item_flow_log GROUP BY substr(day,1,7)"),
    ("期末高付费流失预警中，未登录时间最长的五名玩家是谁？列出编号和天数，同天数按编号升序。", "风控",
     "SELECT user_id,idle_days FROM ads_whale_churn_alert ORDER BY idle_days DESC,user_id LIMIT 5"),
    ("逐项列出观察期内每个活动单日最多的报名人数。", "活动", "SELECT activity,MAX(participants) FROM dws_activity_funnel_daily GROUP BY activity"),
    ("哪些服务器出现过容量超阈，分别有多少天？", "容量", "SELECT server_id,overload_days FROM ads_server_capacity_report WHERE overload_days>0"),
]

L2 = [
    ("按注册操作系统拆分玩家产生的工单数。", "客服 关联",
     "SELECT u.os,COUNT(*) FROM dwd_cs_ticket_detail t JOIN dwd_user_profile u ON t.user_id=u.user_id GROUP BY u.os"),
    ("按玩家所在服务器统计各道具的总消耗量。", "经济 关联",
     "SELECT u.server_id,i.item,SUM(i.consumed) FROM dwd_item_consume_detail i JOIN dwd_user_profile u ON i.user_id=u.user_id GROUP BY u.server_id,i.item"),
    ("按充值下单日与实际退款日间隔的天数，统计退款笔数。", "退款 日期",
     "SELECT CAST(julianday(r.day)-julianday(p.day) AS INT),COUNT(*) FROM ods_refund_log r JOIN ods_payment_order_log p ON r.order_id=p.order_id GROUP BY 1"),
    ("各末次归因渠道带来的玩家，一共成功支付过多少笔订单？", "渠道 支付",
     "SELECT a.channel,COUNT(*) FROM dwd_payment_detail p JOIN dwd_channel_attribution a ON a.user_id=p.user_id WHERE p.status<>'FAILED' GROUP BY a.channel"),
    ("按注册服务器和末次归因渠道，统计发起过支付类工单的去重人数。", "客服 桥接",
     """SELECT u.server_id,a.channel,COUNT(DISTINCT t.user_id) FROM dwd_cs_ticket_detail t
        JOIN dwd_user_profile u ON u.user_id=t.user_id JOIN dwd_channel_attribution a ON a.user_id=u.user_id
        WHERE t.category='支付' GROUP BY u.server_id,a.channel"""),
    ("获得活动曝光当天，报名者与未报名者各自平均在线多少分钟？每次曝光权重相同。", "活动 活跃",
     """SELECT a.joined,AVG(l.minutes) FROM dwd_activity_participate a JOIN dwd_user_daily_login l
        ON a.user_id=l.user_id AND a.day=l.day GROUP BY a.joined"""),
    ("按末次归因渠道统计高付费流失预警玩家的累计净收入总和。", "风控 渠道",
     "SELECT a.channel,SUM(w.net) FROM ads_whale_churn_alert w JOIN dwd_channel_attribution a ON a.user_id=w.user_id GROUP BY a.channel"),
    ("不同实验桶的排位胜率分别是多少？以玩家对局为单位。", "实验 竞技",
     "SELECT u.ab_group,AVG(p.won) FROM dwd_pvp_match_detail p JOIN dwd_user_profile u ON u.user_id=p.user_id WHERE p.mode='排位' GROUP BY u.ab_group"),
    ("在注册当天完成的任务，按任务类型计算奖励总数。", "任务 新客",
     "SELECT q.quest,SUM(q.reward) FROM dwd_quest_complete_detail q JOIN dwd_user_profile u ON u.user_id=q.user_id AND u.reg_day=q.day GROUP BY q.quest"),
    ("每个渠道最终归因的触点，平均比玩家注册早几天？只算有归因点击的玩家。", "投放 桥接",
     """SELECT a.channel,AVG(julianday(u.reg_day)-julianday(c.day)) FROM dwd_user_profile u
        JOIN dwd_channel_attribution a ON u.user_id=a.user_id JOIN ods_ad_click_log c ON a.click_id=c.click_id GROUP BY a.channel"""),
    ("按活动和渠道统计完成活动的去重玩家数。", "活动 渠道",
     "SELECT e.activity,a.channel,COUNT(DISTINCT e.user_id) FROM dwd_activity_participate e JOIN dwd_channel_attribution a ON e.user_id=a.user_id WHERE e.completed=1 GROUP BY e.activity,a.channel"),
    ("发生退款的玩家中，各归因渠道各退回了多少元？按退款流水计算。", "退款 桥接",
     """SELECT a.channel,SUM(r.refund) FROM ods_refund_log r JOIN ods_payment_order_log p ON r.order_id=p.order_id
        JOIN dwd_channel_attribution a ON p.user_id=a.user_id GROUP BY a.channel"""),
    ("按渠道和操作系统统计退款流水笔数。", "四表 桥接",
     """SELECT a.channel,u.os,COUNT(*) FROM ods_refund_log r JOIN ods_payment_order_log p ON p.order_id=r.order_id
        JOIN dwd_user_profile u ON u.user_id=p.user_id JOIN dwd_channel_attribution a ON a.user_id=u.user_id GROUP BY a.channel,u.os"""),
    ("分别统计各公会玩家入会当天赢得的排位对局数，保留零胜公会。", "公会 左连接",
     """SELECT g.guild_id,COUNT(p.match_id) FROM ods_guild_event_log g LEFT JOIN dwd_pvp_match_detail p
        ON g.user_id=p.user_id AND g.day=p.day AND p.won=1 AND p.mode='排位' GROUP BY g.guild_id"""),
    ("每个服在峰值在线超过本服容量阈值的日子里，平均延迟的日均值是多少？", "容量 运维",
     """SELECT h.server_id,AVG(h.avg_ms) FROM dws_server_daily_health h JOIN ads_server_capacity_report c
        ON c.server_id=h.server_id WHERE h.peak>c.capacity GROUP BY h.server_id"""),
    ("每个公会的玩家在入会后（含当天）累计贡献了多少净收入？", "公会 支付",
     """SELECT g.guild_id,SUM(m.net) FROM ods_guild_event_log g JOIN dws_user_daily_metrics m
        ON g.user_id=m.user_id AND m.day>=g.day GROUP BY g.guild_id"""),
    ("按渠道统计在同一天出现过排位胜局和客服工单的去重玩家人数。", "客服 竞技",
     """SELECT a.channel,COUNT(DISTINCT p.user_id) FROM dwd_pvp_match_detail p JOIN dwd_cs_ticket_detail t
        ON p.user_id=t.user_id AND p.day=t.day JOIN dwd_channel_attribution a ON p.user_id=a.user_id
        WHERE p.won=1 AND p.mode='排位' GROUP BY a.channel"""),
    ("各实验桶在注册日当天的首日登录总时长，按注册平台拆分。", "实验 新客",
     """SELECT u.ab_group,u.os,SUM(l.minutes) FROM dwd_user_profile u JOIN dwd_user_daily_login l
        ON l.user_id=u.user_id AND l.day=u.reg_day GROUP BY u.ab_group,u.os"""),
    ("源自抖音归因玩家的退款按退款发生月、注册服务器拆分，各是多少元？", "四表 退款",
     """SELECT substr(r.day,1,7),u.server_id,SUM(r.refund) FROM ods_refund_log r
        JOIN ods_payment_order_log p ON p.order_id=r.order_id JOIN dwd_channel_attribution a ON a.user_id=p.user_id
        JOIN dwd_user_profile u ON u.user_id=p.user_id WHERE a.channel='抖音' GROUP BY 1,2"""),
    ("同一日出现过道具消耗的任务完成人次有多少？按任务类型汇总，一次任务只计一次。", "半连接 粒度",
     """SELECT q.quest,COUNT(*) FROM dwd_quest_complete_detail q JOIN
        (SELECT DISTINCT user_id,day FROM dwd_item_consume_detail) i ON i.user_id=q.user_id AND i.day=q.day GROUP BY q.quest"""),
]

L3 = [
    ("每周竞技积分最高的两个公会是哪两个？列周结算日、公会和积分，同分取公会编号较小者。", "ROW_NUMBER 公会",
     """WITH r AS (SELECT day,guild_id,score,ROW_NUMBER() OVER(PARTITION BY day ORDER BY score DESC,guild_id) AS n
        FROM dws_guild_weekly_rank) SELECT day,guild_id,score FROM r WHERE n<=2"""),
    ("各服峰值在线排名前两档的日期有哪些？保留并列，给出服务器、日期、峰值及名次。", "DENSE_RANK 运维",
     """WITH r AS (SELECT server_id,day,peak,DENSE_RANK() OVER(PARTITION BY server_id ORDER BY peak DESC) AS n
        FROM dws_server_daily_health) SELECT server_id,day,peak,n FROM r WHERE n<=2"""),
    ("DAU 比前一自然日减少的日期有哪些？列出日期和减少人数。", "LAG 活跃",
     """WITH d AS (SELECT day,dau,LAG(dau) OVER(ORDER BY day) AS prev FROM ads_kpi_daily_overview)
        SELECT day,prev-dau FROM d WHERE prev>dau"""),
    ("计算每个完整七日窗口的日均净收入，输出窗口结束日和均值。", "移动均值 窗口",
     """WITH w AS (SELECT day,AVG(net) OVER win AS avg_net,COUNT(*) OVER win AS n FROM ads_kpi_daily_overview
        WINDOW win AS (ORDER BY day ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)) SELECT day,avg_net FROM w WHERE n=7"""),
    ("按自然月计算毛流水截至每天的累计值，列日期和累计流水。", "累计 窗口",
     "SELECT day,SUM(gross) OVER(PARTITION BY substr(day,1,7) ORDER BY day ROWS UNBOUNDED PRECEDING) FROM ads_kpi_daily_overview"),
    ("各渠道按全期净收入从高到低排序，列渠道、净收入和累计占总净收入的比例。并列按渠道名。", "累计占比 渠道",
     """WITH c AS (SELECT channel,SUM(net) AS rev FROM dws_channel_daily_roi GROUP BY channel)
        SELECT channel,rev,1.0*SUM(rev) OVER(ORDER BY rev DESC,channel)/SUM(rev) OVER() FROM c ORDER BY rev DESC,channel"""),
    ("有多笔成功支付的玩家，其首次和第二次成功支付间隔的平均自然日数是多少？同日按订单号排序。", "LEAD 支付",
     """WITH ranked AS (SELECT day,ROW_NUMBER() OVER w AS n,LEAD(day) OVER w AS next_day FROM dwd_payment_detail
        WHERE status<>'FAILED' WINDOW w AS(PARTITION BY user_id ORDER BY day,order_id))
        SELECT AVG(julianday(next_day)-julianday(day)) FROM ranked WHERE n=1 AND next_day IS NOT NULL"""),
    ("全期每个注册平台在线时长最高的玩家是谁？列平台、编号、总分钟，同分取编号小者。", "CTE ROW_NUMBER",
     """WITH durations AS (SELECT u.os,l.user_id,SUM(l.minutes) AS mins FROM dwd_user_profile u JOIN dwd_user_daily_login l
        ON l.user_id=u.user_id GROUP BY u.os,l.user_id), r AS
        (SELECT *,ROW_NUMBER() OVER(PARTITION BY os ORDER BY mins DESC,user_id) AS n FROM durations)
        SELECT os,user_id,mins FROM r WHERE n=1"""),
    ("在相邻两次活跃日期相隔至少七天的人中，每人最长间隔是多少天？", "LAG 回流",
     """WITH gaps AS (SELECT user_id,julianday(day)-julianday(LAG(day) OVER(PARTITION BY user_id ORDER BY day)) AS gap
        FROM dwd_user_daily_login) SELECT user_id,MAX(gap) FROM gaps WHERE gap>=7 GROUP BY user_id"""),
    ("金币累计净投放首次达到1000是哪天？给出日期和当日累计值。", "累计 道具",
     """WITH b AS (SELECT day,SUM(balance) OVER(ORDER BY day) AS stock FROM ads_economy_inflation_daily WHERE item='金币')
        SELECT day,stock FROM b WHERE stock>=1000 ORDER BY day LIMIT 1"""),
    ("按月找出支付失败笔数最多的日期，给出月份、日期、笔数；并列时取最早日期。", "排行 订单",
     """WITH d AS (SELECT day,COUNT(*) AS n FROM ods_payment_order_log WHERE pay_status='FAILED' GROUP BY day),
        r AS (SELECT *,ROW_NUMBER() OVER(PARTITION BY substr(day,1,7) ORDER BY n DESC,day) AS pos FROM d)
        SELECT substr(day,1,7),day,n FROM r WHERE pos=1"""),
    ("每类活动全期曝光、报名、完成人日以及报名到完成转化率各是多少？先按活动日去重再跨日汇总。", "CTE 漏斗",
     """WITH daily AS (SELECT activity,day,COUNT(DISTINCT user_id) AS e,
        COUNT(DISTINCT CASE WHEN joined=1 THEN user_id END) AS j,COUNT(DISTINCT CASE WHEN completed=1 THEN user_id END) AS f
        FROM dwd_activity_participate GROUP BY activity,day), totals AS
        (SELECT activity,SUM(e) AS e,SUM(j) AS j,SUM(f) AS f FROM daily GROUP BY activity)
        SELECT activity,e,j,f,1.0*f/NULLIF(j,0) FROM totals"""),
    ("给出连续两个周日均有记录的公会本周相对上周的积分变化，列本周日期、公会和变化量。", "LAG 公会",
     """WITH s AS (SELECT *,LAG(score) OVER w AS prev,LAG(day) OVER w AS prev_day FROM dws_guild_weekly_rank
        WINDOW w AS(PARTITION BY guild_id ORDER BY day)) SELECT day,guild_id,score-prev FROM s WHERE day=date(prev_day,'+7 days')"""),
    ("对每个注册玩家计算最长连续登录天数，输出编号和天数。", "连续区间 留存",
     """WITH numbered AS (SELECT user_id,day,julianday(day)-ROW_NUMBER() OVER(PARTITION BY user_id ORDER BY day) AS island
        FROM dwd_user_daily_login), streaks AS (SELECT user_id,island,COUNT(*) AS n FROM numbered GROUP BY user_id,island)
        SELECT user_id,MAX(n) FROM streaks GROUP BY user_id"""),
    ("各客服类别处理最慢的已解决工单分别是哪一张？列类别、工单号和小时数，并列取工单号最小者。", "ROW_NUMBER 客服",
     """WITH ranked AS (SELECT *,ROW_NUMBER() OVER(PARTITION BY category ORDER BY hours DESC,ticket_id) AS pos
        FROM dwd_cs_ticket_detail WHERE resolved=1) SELECT category,ticket_id,hours FROM ranked WHERE pos=1"""),
    ("各服务器在哪一天首次超过容量阈值？同时给出该日超过阈值的人数。", "CTE 容量",
     """WITH breaches AS (SELECT h.server_id,h.day,h.peak-c.capacity AS excess FROM dws_server_daily_health h
        JOIN ads_server_capacity_report c ON c.server_id=h.server_id WHERE h.peak>c.capacity),
        r AS (SELECT *,ROW_NUMBER() OVER(PARTITION BY server_id ORDER BY day) AS n FROM breaches)
        SELECT server_id,day,excess FROM r WHERE n=1"""),
    ("按归因渠道找出净贡献最高的玩家，给出渠道、编号、净收入，保留并列冠军。", "DENSE_RANK 渠道",
     """WITH p AS (SELECT a.channel,m.user_id,SUM(m.net) AS n FROM dws_user_daily_metrics m
        JOIN dwd_channel_attribution a ON m.user_id=a.user_id GROUP BY a.channel,m.user_id),
        r AS (SELECT *,DENSE_RANK() OVER(PARTITION BY channel ORDER BY n DESC) AS pos FROM p)
        SELECT channel,user_id,n FROM r WHERE pos=1"""),
    ("每个活动日的完成人数高出该活动全期有曝光日均值的记录有哪些？列活动、日期、人数。", "窗口 活动",
     """WITH f AS (SELECT *,AVG(finishers) OVER(PARTITION BY activity) AS avg_f FROM dws_activity_funnel_daily)
        SELECT activity,day,finishers FROM f WHERE finishers>avg_f"""),
    ("有过支付类客服工单的玩家中，多少人在首张支付工单的次日仍登录？", "CTE 次日",
     """WITH tickets AS (SELECT user_id,MIN(day) AS first_day FROM dwd_cs_ticket_detail WHERE category='支付' GROUP BY user_id),
        returned AS (SELECT t.user_id FROM tickets t JOIN dwd_user_daily_login l ON l.user_id=t.user_id AND l.day=date(t.first_day,'+1 day'))
        SELECT COUNT(*) FROM returned"""),
    ("逐月列出当月日净收入的中位数，偶数天取中间两天的均值。", "ROW_NUMBER 中位数",
     """WITH r AS (SELECT substr(day,1,7) AS month,net,ROW_NUMBER() OVER(PARTITION BY substr(day,1,7) ORDER BY net,day) AS pos,
        COUNT(*) OVER(PARTITION BY substr(day,1,7)) AS n FROM ads_kpi_daily_overview)
        SELECT month,AVG(net) FROM r WHERE pos IN ((n+1)/2,(n+2)/2) GROUP BY month"""),
]

L4 = [
    ("按下单月份统计净付费收入，成功订单扣实际退款，部分退款也要计入。", "净收入 部分退款",
     "SELECT substr(day,1,7),SUM(net) FROM dwd_payment_detail GROUP BY 1"),
    ("按现金发生日计算每天实际收进的充值减当天退回的现金，列所有有收付的日期和金额。", "现金流 跨日退款",
     """WITH cash AS (SELECT day,amount AS change FROM ods_payment_order_log WHERE pay_status='SUCCESS'
        UNION ALL SELECT day,-refund FROM ods_refund_log) SELECT day,SUM(change) FROM cash GROUP BY day"""),
    ("逐日给出按净收入计算的 ARPU，未付费活跃用户也进入分母。", "ARPU 分母",
     "SELECT day,1.0*net/dau FROM ads_kpi_daily_overview"),
    ("全期按付费玩家去重计算净 ARPPU，包含成功支付后全额退款的玩家。", "ARPPU 去重",
     "SELECT 1.0*SUM(net)/COUNT(DISTINCT user_id) FROM dwd_payment_detail WHERE status<>'FAILED'"),
    ("逐月计算人日加权的付费渗透率，同一人不同日分别计入。", "付费渗透 加权",
     "SELECT substr(day,1,7),1.0*SUM(payers)/SUM(dau) FROM ads_kpi_daily_overview GROUP BY 1"),
    ("全期成熟注册同期群整体次日留存率是多少？按注册人数加权。", "次留 成熟同期群",
     "SELECT 1.0*SUM(d1)/SUM(installs) FROM dws_retention_cohort_base WHERE d1 IS NOT NULL"),
    ("注册后恰好第七天回访的留存率，按注册月份拆分，剔除观察不足的用户。", "七留 成熟同期群",
     "SELECT substr(reg_day,1,7),1.0*SUM(d7)/SUM(installs) FROM dws_retention_cohort_base WHERE d7 IS NOT NULL GROUP BY 1"),
    ("从注册日算起七个自然日，各归因渠道的成熟新用户平均净 LTV 是多少？", "LTV7 加权",
     "SELECT channel,1.0*SUM(net7)/SUM(installs) FROM ads_channel_ltv_report GROUP BY channel"),
    ("按注册月和渠道列出成熟用户的七日总净收入和每注册用户七日净收入。", "LTV7 同期群",
     "SELECT substr(reg_day,1,7),channel,SUM(net7),1.0*SUM(net7)/SUM(installs) FROM ads_channel_ltv_report GROUP BY 1,channel"),
    ("有实际投放成本的渠道，全期以净利润除以点击成本计算的 ROI 各是多少？这里只扣投放成本。", "ROI 零成本",
     "SELECT channel,1.0*(SUM(net)-SUM(cost))/SUM(cost) FROM dws_channel_daily_roi GROUP BY channel HAVING SUM(cost)>0"),
    ("全期按金额计的退款率是多少？分母是支付成功的原始面额。", "退款率 金额",
     "SELECT 1.0*SUM(refund)/SUM(amount) FROM dwd_payment_detail WHERE status<>'FAILED'"),
    ("成功支付的订单中，有退款的订单占比是多少？全退和部分退款都算。", "退款率 笔数",
     "SELECT AVG(CASE WHEN refund>0 THEN 1.0 ELSE 0 END) FROM dwd_payment_detail WHERE status<>'FAILED'"),
    ("各活动按曝光人日加权的全链路完成率是多少？", "漏斗 分母",
     "SELECT activity,1.0*SUM(finishers)/SUM(exposed) FROM dws_activity_funnel_daily GROUP BY activity"),
    ("实验 B 相对 A 的注册首日付费率提升是多少？输出相对提升以及百分点差两个数。", "实验 相对提升",
     """SELECT b.rate/NULLIF(a.rate,0)-1,100*(b.rate-a.rate) FROM ads_abtest_lift_summary a
        CROSS JOIN ads_abtest_lift_summary b WHERE a.ab_group='A' AND b.ab_group='B'"""),
    ("各道具全期总产出除以总消耗的供需比是多少？", "供需比 加权",
     "SELECT item,1.0*SUM(produced)/NULLIF(SUM(consumed),0) FROM dws_item_daily_economy GROUP BY item"),
    ("逐服给出全期监控可用率，按正常采样点占比计算。", "可用率 采样",
     "SELECT server_id,1.0*SUM(healthy)/SUM(samples) FROM dws_server_daily_health GROUP BY server_id"),
    ("每月去重的月活玩家有多少？同一玩家多天上线仅计一次。", "MAU 去重",
     "SELECT substr(day,1,7),COUNT(DISTINCT user_id) FROM dwd_user_daily_login GROUP BY 1"),
    ("每种系统的玩家注册首日付费转化率各是多少？仅看成功订单，一个玩家至多计一次。", "首付 转化",
     """SELECT u.os,AVG(1.0*m.paid) FROM dwd_user_profile u JOIN dws_user_daily_metrics m
        ON m.user_id=u.user_id AND m.day=u.reg_day GROUP BY u.os"""),
    ("按全期玩家去重统计各渠道成功付费渗透率，分母为该渠道全部注册玩家。", "渗透率 注册分母",
     """SELECT a.channel,1.0*COUNT(DISTINCT p.user_id)/COUNT(DISTINCT a.user_id) FROM dwd_channel_attribution a
        LEFT JOIN dwd_payment_detail p ON a.user_id=p.user_id AND p.status<>'FAILED' GROUP BY a.channel"""),
    ("期末至少3天未登录且累计净付费达到300元的玩家，占全部累计净付费达到300元玩家的比例是多少？", "流失 阈值",
     """WITH spenders AS (SELECT user_id FROM dws_user_daily_metrics GROUP BY user_id HAVING SUM(net)>=300)
        SELECT 1.0*COUNT(w.user_id)/COUNT(*) FROM spenders s LEFT JOIN ads_whale_churn_alert w ON s.user_id=w.user_id"""),
]

LEVELS = {"L1_single_table": L1, "L2_multi_join": L2, "L3_window_cte": L3, "L4_metric_trap": L4}
