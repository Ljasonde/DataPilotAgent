"""Physical grains and business labels persisted in SQLite DDL comments."""

from dataclasses import dataclass


# Each row describes one physical table. Column types come from the glossary.
@dataclass(frozen=True)
class Table:
    domain: str
    label: str
    fields: str
    key: str
    references: str = ""


T = Table
USER = "user_id:ods_user_register_log.user_id"
PROFILE = "user_id:dwd_user_profile.user_id"
TABLES = {
    "ods_user_register_log": T("用户", "玩家首次注册，一人一条", "user_id reg_day server_id os ab_group", "user_id"),
    "ods_user_login_log": T("活跃", "登录会话流水，一次会话一条", "session_id user_id day start_minute minutes", "session_id", USER),
    "ods_payment_order_log": T("付费", "充值订单流水，保留支付失败订单", "order_id user_id day amount pay_status", "order_id", USER),
    "ods_refund_log": T("付费", "成功退款流水，退款日可以晚于下单日", "refund_id order_id day refund", "refund_id", "order_id:ods_payment_order_log.order_id"),
    "ods_item_flow_log": T("经济", "道具账本，正数产出负数消耗", "flow_id user_id day item qty", "flow_id", USER),
    "ods_guild_event_log": T("公会", "首次入会事件，观察期内不换会", "event_id user_id day guild_id", "event_id", USER),
    "ods_ad_click_log": T("投放", "投放点击触点，同一玩家允许多个渠道触点", "click_id user_id day channel cost", "click_id", USER),
    "ods_server_heartbeat_log": T("运维", "每服每日六个定时监控采样点", "sample_id server_id day online latency_ms is_up", "sample_id"),
    "dwd_user_profile": T("用户", "玩家注册画像及实验随机分桶", "user_id reg_day server_id os ab_group", "user_id", USER),
    "dwd_user_daily_login": T("活跃", "玩家每日登录去重及在线时长", "user_id day sessions minutes", "user_id day", PROFILE),
    "dwd_payment_detail": T("付费", "订单粒度支付明细，按下单日归属最终退款", "order_id user_id day amount refund net status", "order_id", PROFILE+" order_id:ods_payment_order_log.order_id"),
    "dwd_item_consume_detail": T("经济", "道具消耗明细，消耗量为正值", "flow_id user_id day item consumed", "flow_id", PROFILE+" flow_id:ods_item_flow_log.flow_id"),
    "dwd_quest_complete_detail": T("任务", "任务服务完成事件", "quest_id user_id day quest reward", "quest_id", PROFILE),
    "dwd_pvp_match_detail": T("竞技", "每场排位或公会战的双方玩家战绩，各一行", "match_id user_id day mode won score", "match_id user_id", PROFILE),
    "dwd_guild_member_snapshot": T("公会", "每周日结束时的在会成员快照", "day guild_id user_id", "day user_id", PROFILE),
    "dwd_channel_attribution": T("投放", "注册前最后点击归因，未触达归为自然量", "user_id channel click_id", "user_id", PROFILE+" click_id:ods_ad_click_log.click_id"),
    "dwd_activity_participate": T("活动", "活动服务曝光，含报名与完成标记", "exposure_id user_id day activity joined completed", "exposure_id", PROFILE),
    "dwd_cs_ticket_detail": T("客服", "客服系统工单，未解决工单无处理时长", "ticket_id user_id day category resolved hours", "ticket_id", PROFILE),
    "dws_user_daily_metrics": T("用户", "每活跃玩家每天一行，含当日付费及净收入", "user_id day minutes paid gross net", "user_id day", PROFILE),
    "dws_channel_daily_roi": T("投放", "归因渠道日收入与实际点击日成本", "day channel net cost", "day channel"),
    "dws_item_daily_economy": T("经济", "道具每日产出、消耗和净投放", "day item produced consumed balance", "day item"),
    "dws_guild_weekly_rank": T("公会", "周日结算的公会战周积分与在会成员数", "day guild_id members score", "day guild_id"),
    "dws_server_daily_health": T("运维", "服务器每日峰值在线与正常采样数", "day server_id peak samples healthy avg_ms", "day server_id"),
    "dws_activity_funnel_daily": T("活动", "每日每活动曝光、报名、完成人数", "day activity exposed participants finishers", "day activity"),
    "dws_abtest_exposure_daily": T("实验", "实验以注册激活为曝光，统计同日首日转化", "day ab_group exposed payers gross", "day ab_group"),
    "dws_retention_cohort_base": T("留存", "注册同期群及次日、七日回访人数，未成熟为空", "reg_day installs d1 d7", "reg_day"),
    "ads_kpi_daily_overview": T("经营", "游戏每日活跃、付费人数和流水概览", "day dau payers gross net", "day"),
    "ads_channel_ltv_report": T("投放", "成熟同期群按归因渠道汇总七日净收入和注册人数", "reg_day channel installs net7", "reg_day channel"),
    "ads_whale_churn_alert": T("风控", "期末累计净收入达300元且至少3天未登录的玩家", "user_id last_day idle_days net", "user_id", PROFILE),
    "ads_economy_inflation_daily": T("经济", "按道具日汇总供需比，零消耗为空", "day item balance supply_ratio", "day item"),
    "ads_abtest_lift_summary": T("实验", "实验组与对照组首日付费率及相对提升", "ab_group exposed payers rate lift", "ab_group"),
    "ads_server_capacity_report": T("运维", "各服峰值、容量阈值和超阈天数", "server_id peak capacity overload_days", "server_id"),
}

# Monetary amounts are integral yuan, including partial refunds.
_TEXT = """
reg_day 注册日期
day 业务日期
server_id 服务器编号
os 操作系统
ab_group 实验分组
pay_status 原始支付状态
item 道具种类
guild_id 公会编号
channel 来源渠道
status 订单最终状态
quest 任务类型
activity 活动名称
mode 对局模式
category 工单类别
last_day 最近活跃日期
"""
_INT = """
user_id 玩家内部编号
session_id 会话编号
minutes 在线分钟数
start_minute 本地当日第几分钟开始会话
order_id 充值订单号
amount 订单面额（元）
refund_id 退款流水号
refund 成功退款金额（元）
flow_id 道具流水号
qty 变动数量（带符号）
event_id 公会事件编号
click_id 点击流水号
cost 广告支出（元）
sample_id 监控采样编号
online 实时在线人数
latency_ms 服务延迟（毫秒）
is_up 可用性标记
sessions 登录会话数
net 最终净收入（元）
consumed 消耗数量
quest_id 任务完成事件编号
reward 任务奖励数
match_id 对局记录编号
won 胜局标记
score 竞技积分
exposure_id 曝光事件编号
joined 报名标记
completed 完成标记
ticket_id 工单编号
resolved 解决标记
hours 解决时长（小时）
paid 当日有成功支付标记
gross 成功支付毛流水（元）
produced 产出数量
balance 净投放数量
members 在会成员数
peak 峰值在线人数
samples 总采样数
healthy 正常采样数
exposed 曝光人数
participants 报名人数
finishers 完成人数
payers 成功支付人数
installs 注册人数
d1 次日回访人数
d7 第七日回访人数
dau 日活跃人数
net7 前七个自然日净收入（元）
idle_days 截至期末未登录天数
capacity 单服容量阈值
overload_days 超阈天数
"""
_REAL = """
avg_ms 平均延迟（毫秒）
supply_ratio 产出与消耗比
rate 首日付费率
lift 相对对照组提升率
"""
COLUMNS = {}
for dtype, glossary in [("TEXT", _TEXT), ("INTEGER", _INT), ("REAL", _REAL)]:
    for entry in glossary.strip().splitlines():
        field, label = entry.split(maxsplit=1)
        COLUMNS[field] = (dtype, label)


def create_tables(conn):
    for name, table in TABLES.items():
        definitions = []
        optional = {"d1", "d7", "supply_ratio", "lift", "hours"}
        if name == "dwd_channel_attribution":
            optional.add("click_id")
        for field in table.fields.split():
            dtype, label = COLUMNS[field]
            nullability = "" if field in optional else " NOT NULL"
            definitions.append(f"{field} {dtype}{nullability} /* {label} */")
        definitions.append(f"PRIMARY KEY ({', '.join(table.key.split())})")
        for reference in table.references.split():
            field, target = reference.split(":")
            parent, pk = target.split(".")
            definitions.append(f"FOREIGN KEY ({field}) REFERENCES {parent} ({pk})")
        body = ",\n  ".join(definitions)
        conn.execute(f"CREATE TABLE {name} ( /* {table.domain} | {table.label} */\n  {body}\n)")
