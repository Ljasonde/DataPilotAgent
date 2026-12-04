"""Generate linked events for a 70-day live-operations season."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from random import Random


START = date(2025, 1, 6)
DAYS = 70
SERVERS = ("青龙", "白虎", "朱雀", "玄武")
CHANNELS = ("抖音", "哔哩哔哩", "应用商店")
ITEMS = ("金币", "强化石", "副本券")


def insert_rows(conn, name, rows):
    if rows:
        placeholders = ", ".join("?" for _ in rows[0])
        conn.executemany(f"INSERT INTO {name} VALUES ({placeholders})", rows)


def generate_events(seed):
    rng = Random(seed)
    dates = [(START + timedelta(days=i)).isoformat() for i in range(DAYS)]
    rows = defaultdict(list)
    concurrent = Counter()
    match_queue = defaultdict(list)
    for uid in range(1, 1401):
        registration = rng.randrange(DAYS)
        server = rng.choice(SERVERS)
        arm = rng.choice(("A", "B"))
        rows["ods_user_register_log"].append(
            (uid, dates[registration], server, rng.choice(("Android", "iOS", "PC")), arm)
        )
        if rng.random() < 0.8:
            for _ in range(rng.randint(1, 3)):
                touch = max(0, registration - rng.randrange(4))
                clicks = rows["ods_ad_click_log"]
                clicks.append((len(clicks)+1, uid, dates[touch], rng.choice(CHANNELS), rng.randint(1, 12)))

        last = min(DAYS-1, registration + rng.randint(5, 95))
        propensity = rng.uniform(0.18, 0.78)
        whale = rng.random() < 0.12
        wallet = Counter()
        guild_day = registration + rng.randrange(5) if rng.random() < 0.7 else DAYS
        guild_id = None
        for idx in range(registration, last+1):
            if idx != registration and rng.random() > propensity:
                continue
            day = dates[idx]
            sessions = rows["ods_user_login_log"]
            starts = [rng.randint(1120, 1210)]
            if rng.random() < 0.4:
                starts.append(rng.randint(420, 760))
            for start in sorted(starts):
                duration = rng.randint(8, 95)
                sessions.append((len(sessions)+1, uid, day, start, duration))
                for minute in range(0, 1440, 240):
                    if start <= minute < start + duration:
                        concurrent[day, server, minute] += 1

            if guild_id is None and idx >= guild_day:
                guilds = rows["ods_guild_event_log"]
                guild_id = f"{server}-{rng.randint(1, 4)}"
                guilds.append((len(guilds)+1, uid, day, guild_id))

            purchase_p = (0.48 if whale else 0.065) + (0.035 if arm == "B" and idx == registration else 0)
            if rng.random() < purchase_p:
                for _ in range(1 + int(rng.random() < 0.1)):
                    orders = rows["ods_payment_order_log"]
                    order_id = len(orders) + 1
                    amount = rng.choice((68, 128, 328, 648) if whale else (6, 18, 30, 68))
                    ok = rng.random() >= 0.07
                    orders.append((order_id, uid, day, amount, "SUCCESS" if ok else "FAILED"))
                    if ok and rng.random() < 0.14:
                        refund_day = min(DAYS-1, idx+rng.randrange(4))
                        refunds = rows["ods_refund_log"]
                        refund = amount if rng.random() < 0.6 else amount//2
                        refunds.append((len(refunds)+1, order_id, dates[refund_day], refund))

            item = rng.choice(ITEMS)
            grant = rng.randint(1, 20)
            flows = rows["ods_item_flow_log"]
            flows.append((len(flows)+1, uid, day, item, grant))
            wallet[item] += grant
            if rng.random() < 0.6:
                quests = rows["dwd_quest_complete_detail"]
                reward = rng.randint(3, 12)
                quests.append((len(quests)+1, uid, day, rng.choice(("巡逻", "护送", "讨伐")), reward))
                flows.append((len(flows)+1, uid, day, "金币", reward))
                wallet["金币"] += reward
            if rng.random() < 0.76:
                spent = rng.randint(1, min(wallet[item], 32))
                flows.append((len(flows)+1, uid, day, item, -spent))
                wallet[item] -= spent

            if rng.random() < 0.5:
                match_queue[day, server].append((uid, guild_id))
            if rng.random() < 0.65:
                events = rows["dwd_activity_participate"]
                joined = int(rng.random() < 0.55)
                completed = int(joined and rng.random() < 0.62)
                events.append((len(events)+1, uid, day, rng.choice(("春季远征", "竞技周", "宝藏岛")), joined, completed))
            if rng.random() < 0.025:
                tickets = rows["dwd_cs_ticket_detail"]
                resolved = int(rng.random() < 0.82)
                tickets.append((len(tickets)+1, uid, day, rng.choice(("支付", "登录", "玩法")),
                                resolved, rng.randint(1, 48) if resolved else None))
    matches = rows["dwd_pvp_match_detail"]
    match_id = 0
    for (day, _server), queue in sorted(match_queue.items()):
        rng.shuffle(queue)
        for (winner, guild), (loser, rival) in zip(queue[::2], queue[1::2]):
            match_id += 1
            mode = "公会战" if guild and rival and guild != rival and rng.random() < 0.6 else "排位"
            matches.append((match_id, winner, day, mode, 1, rng.randint(8, 20)))
            matches.append((match_id, loser, day, mode, 0, rng.randint(0, 5)))
    samples = rows["ods_server_heartbeat_log"]
    for day in dates:
        for server in SERVERS:
            for minute in range(0, 1440, 240):
                up = int(rng.random() >= 0.012)
                online = concurrent[day, server, minute] if up else 0
                samples.append((len(samples)+1, server, day, online, rng.randint(15, 70)+online, up))
    return rows
