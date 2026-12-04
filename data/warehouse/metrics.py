from datapilot.schemas import MetricDef


def metric(key, name, aliases, formula, tables, caveats):
    return MetricDef(metric_id=key, name=name, aliases=aliases.split("|"), formula_desc=formula,
                     recommended_tables=tables.split(), caveats=caveats.split("|"))


METRICS = [
    metric("dau", "日活跃人数", "DAU|日活", "自然日内登录的去重玩家数", "dwd_user_daily_login ads_kpi_daily_overview", "同一玩家多次登录仅计一次"),
    metric("gross", "支付毛流水", "流水|充值总额", "成功支付订单面额之和（元）", "ods_payment_order_log dwd_payment_detail", "包含后来退款订单的原始面额|排除支付失败订单"),
    metric("net", "净付费收入", "净收入|净流水", "成功支付面额减观察期内实际退款，归属下单日", "dwd_payment_detail ods_refund_log", "部分退款只扣实际退款额|结算现金流按退款日另算"),
    metric("arpu", "活跃用户平均收入", "ARPU|每活跃用户收入", "每日净收入 / 当日去重登录人数", "ads_kpi_daily_overview dws_user_daily_metrics", "多人多日合并须明确按人或人日|包含未付费用户"),
    metric("arppu", "付费用户平均收入", "ARPPU|付费客单用户收入", "每日净收入 / 当日成功支付去重人数", "ads_kpi_daily_overview dwd_payment_detail", "全额退款者仍为成功支付者|分母非订单数"),
    metric("penetration", "付费渗透率", "付费率|支付渗透", "每日成功付费去重人数 / DAU", "dws_user_daily_metrics ads_kpi_daily_overview", "失败订单不计|跨日需明确加权粒度"),
    metric("d1", "次日留存率", "次留|D1", "注册日后第1个自然日登录的新玩家 / 该日注册人数", "dws_retention_cohort_base dwd_user_daily_login", "未到观察日的同期群排除|只计准确次日回访"),
    metric("d7", "七日留存率", "七留|D7", "注册后第7个自然日登录人数 / 同期注册人数", "dws_retention_cohort_base", "未成熟的同期群排除|并非七日内任意回访"),
    metric("ltv7", "七日用户生命周期价值", "LTV7|七日LTV", "成熟同期群注册日及随后6日净收入 / 全部注册玩家", "ads_channel_ltv_report dwd_channel_attribution", "排除未观察满7日的注册用户|含自然渠道"),
    metric("roi", "广告投放回报率", "ROI|投放收益率", "(归因净收入 - 点击成本) / 点击成本", "dws_channel_daily_roi dwd_channel_attribution", "零成本返回NULL|日成本按点击日归属"),
    metric("refund_rate", "金额退款率", "退款率|退款金额占比", "成功退款金额 / 成功支付毛流水，按下单同期群", "dwd_payment_detail", "并非退款订单数占比"),
    metric("funnel", "活动全链路转化率", "曝光完成率|活动漏斗", "单活动日去重完成人数 / 同活动日去重曝光人数", "dws_activity_funnel_daily", "报名到完成转化的分母为报名人数"),
    metric("lift", "实验付费相对提升", "AB提升|相对lift", "实验组注册首日付费率 / 对照组注册首日付费率 - 1", "ads_abtest_lift_summary dws_abtest_exposure_daily", "A为对照组|区分相对提升与百分点差"),
    metric("supply", "道具供需比", "经济通胀|产消比", "同种道具产出数量 / 消耗数量", "dws_item_daily_economy ads_economy_inflation_daily", "消耗量取正值|零消耗返回NULL"),
    metric("availability", "服务可用率", "可用性|在线率", "正常心跳采样点数 / 总采样点数", "dws_server_daily_health", "采样点等间隔|不可使用峰值在线人数替代"),
]
