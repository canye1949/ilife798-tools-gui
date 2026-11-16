# -*- coding: utf-8 -*-
import json, sys
sys.path.insert(0, ".")
import ilife798_pc as pc

# 1) 任务列表解析：limits 里的 -1 表示已达上限，应折算成 limit
payload = {
    "code": 0,
    "data": {
        "missions": [
            {"refId": "1705776998", "name": "视频30秒", "score": 30, "limit": 3},
            {"refId": "ad-news", "name": "看资讯", "score": 10, "limit": 2},
            {"refId": "ad-fin", "name": "借贷红包", "score": 50, "limit": 1},
        ],
        "dailyRSP": {"adId": "ad-signin", "score": 5},
        "accScoreRsp": {
            "validScore": 120, "totalScore": 980,
            "limits": [
                {"refId": "1705776998", "limit": -1},
                {"refId": "ad-news", "limit": 1},
            ],
            "daily": {"week": 0, "ltime": 0},
        },
    },
}

r = pc.parse_mission_list(payload["data"], True)
assert r["valid"] == 120 and r["total"] == 980, r
assert r["daily_ad_id"] == "ad-signin" and r["daily_score"] == 5, r
by = {m["ad_id"]: m for m in r["missions"]}
assert by["1705776998"]["done"] == 3 and by["1705776998"]["limit"] == 3, by["1705776998"]
assert by["ad-news"]["done"] == 1, by["ad-news"]
assert by["ad-fin"]["done"] == 0, by["ad-fin"]
print("ok   任务解析（-1 折算已达上限）")

# 2) 合并双通道：同 adId 取最大 score / 最大 done
merged = pc.merge_missions([
    {"missions": [{"ad_id": "a", "name": "任务A", "score": 10, "limit": 2, "done": 1, "is_app": True}],
     "week_mask": 0, "daily_ad_id": "", "daily_score": 5, "is_app": True},
    {"missions": [{"ad_id": "a", "name": "", "score": 20, "limit": 2, "done": 0, "is_app": False}],
     "week_mask": 0, "daily_ad_id": "", "daily_score": 5, "is_app": False},
])
assert len(merged) == 1 and merged[0]["score"] == 20 and merged[0]["done"] == 1, merged
print("ok   双通道合并")

# 3) 签到请求体字段名按通道变化
class Fake(pc.Client):
    def __init__(self):
        super().__init__("https://x/", "APP", "MINI")
        self.seen = None
    def _post_score_send(self, token, uid, ad_id, body, is_app):
        self.seen = body
        return {"success": True, "code": 0, "msg": ""}

c = Fake()
c.sign_in("t", "u", 3, "ad-signin", 5, True)
assert c.seen == {"weekday": 3, "adId": "ad-signin", "addScore": 5, "addScoreType": 1}, c.seen
c.sign_in("t", "u", 3, "ad-signin", 5, False)
assert c.seen == {"weekDay": 3, "adId": "ad-signin"}, c.seen
print("ok   签到请求体分通道字段名")

# 4) 任务请求体：视频任务 addScoreType=2，其余=4；小程序只发 adId+type
c.execute_mission("t", "u", "1705776998", 30, True)
assert c.seen == {"adId": "1705776998", "type": 101, "addScore": 30, "addScoreType": 2}, c.seen
c.execute_mission("t", "u", "ad-news", 10, True)
assert c.seen["addScoreType"] == 4, c.seen
c.execute_mission("t", "u", "ad-news", 10, False)
assert c.seen == {"adId": "ad-news", "type": 101}, c.seen
print("ok   任务请求体分通道")

# 5) 跨周签到位图作废
now = 1_700_000_000_000
mask = pc.weekly_sign_mask(127, now - 8 * 86400 * 1000, now)
assert mask == 0, mask
mask = pc.weekly_sign_mask(127, now, now)
assert mask == 127, mask
print("ok   跨周签到位图")

print("\nSMOKE PASS")
