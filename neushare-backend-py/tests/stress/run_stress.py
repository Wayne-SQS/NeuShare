"""极端/破坏性压测：并发、竞态、网络波动、暴力输入。

不追求"跑通业务"，专门打正常情况下不会出现的边界：

    读放大      200 并发看同一个资源（view_count 会不会丢更新）
    双击风暴    同一用户 60 并发点赞/取消（唯一键 + 计数 + 事务）
    开关风暴    多账号对多资源高频 like/unlike（计数漂移、负数、残留行）
    网络波动    客户端超时/半截请求/直接断连（半途请求会不会污染库）
    暴力登录    几百次错密码（限流、锁定、信息泄露）
    JWT 乱造    alg=none、篡改签名、超长 token（能不能绕过）
    极端输入    超长关键词、超大分页、SQLi、路径穿越、畸形 JSON
    上传洪泛    几十个 4MB 并发上传（内存/磁盘/句柄）
    连接池打满  200 并发打 10 条连接的池（排队策略与超时）

用法（先准备种子态数据库，见 ../contract/seed/README.md）:

    python tests/stress/run_stress.py --scenario all
    python tests/stress/run_stress.py --scenario toggle --workers 96

注意：除只读场景外都会改库，**必须**在可丢弃的库上跑，跑完重导种子。
"""
from __future__ import annotations

import argparse
import json
import os
import random
import socket
import threading
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.contract.replay import Backend  # noqa: E402

BASE = os.environ.get("CONTRACT_BASE_URL", "http://127.0.0.1:8080")

USERS = {"student": ("20240001", "123456"), "teacher": ("T20240001", "123456"), "admin": ("admin", "123456")}

_lat: list[float] = []


def pct(values, p):
    if not values:
        return 0.0
    values = sorted(values)
    idx = min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))
    return values[idx] * 1000


def client(role: str | None = None, timeout: float = 15.0) -> httpx.Client:
    headers = {"Accept-Language": "zh-CN"}
    if role and role != "anon":
        headers["Authorization"] = f"Bearer {TOKENS[role]}"
    return httpx.Client(base_url=BASE, timeout=timeout, headers=headers, follow_redirects=False)


TOKENS: dict[str, str] = {}
_local = threading.local()


def thread_client(role: str | None = None, timeout: float = 15.0) -> httpx.Client:
    """每线程复用一个 Client：压测时新建 Client 的开销会污染延迟数据。"""
    key = f"{role}|{timeout}"
    cache = getattr(_local, "clients", None)
    if cache is None:
        cache = _local.clients = {}
    if key not in cache:
        headers = {"Accept-Language": "zh-CN"}
        if role and role != "anon":
            headers["Authorization"] = f"Bearer {TOKENS[role]}"
        cache[key] = httpx.Client(base_url=BASE, timeout=timeout, headers=headers, follow_redirects=False)
    return cache[key]


def load_tokens() -> None:
    b = Backend(BASE)
    try:
        for role, (u, p) in USERS.items():
            res = b.request("POST", "/api/auth/login", "anon", json_body={"username": u, "password": p})
            if res.status != 200 or not (res.json.get("data") or {}).get("token"):
                raise RuntimeError(f"{role} 登录失败: {res.status} {res.body[:200]!r}")
            TOKENS[role] = res.json["data"]["token"]
    finally:
        b.close()


class Stat:
    def __init__(self):
        self.status: dict[int, int] = {}
        self.code: dict[str, int] = {}
        self.errors: list[str] = []
        self.lat: list[float] = []

    def add(self, t0: float, status: int | None = None, body=None, exc: Exception | None = None):
        self.lat.append((time.perf_counter() - t0))
        if exc is not None:
            key = type(exc).__name__
            self.status[key] = self.status.get(key, 0) + 1
            if len(self.errors) < 6:
                self.errors.append(f"{key}: {exc}"[:160])
            return
        self.status[status] = self.status.get(status, 0) + 1
        if isinstance(body, dict):
            c = str(body.get("code"))
            self.code[c] = self.code.get(c, 0) + 1
            if c != "200" and len(self.errors) < 6:
                self.errors.append(f"code={c} msg={str(body.get('message'))[:80]}")

    def summary(self) -> dict:
        return {
            "n": len(self.lat),
            "rps": round(len(self.lat) / max(sum(self.lat), 1e-9), 1),
            "p50_ms": round(pct(self.lat, 50), 1),
            "p95_ms": round(pct(self.lat, 95), 1),
            "p99_ms": round(pct(self.lat, 99), 1),
            "max_ms": round(max(self.lat) * 1000, 1) if self.lat else 0,
            "http": dict(self.status),
            "code": dict(self.code),
            "samples": self.errors,
        }


def fan_out(jobs, workers: int):
    """jobs: list of callables -> list of (index, result, exc)."""
    out = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(fn): i for i, fn in enumerate(jobs)}
        for fut in as_completed(futs):
            try:
                out.append((futs[fut], fut.result(), None))
            except Exception as exc:  # noqa: BLE001
                out.append((futs[fut], None, exc))
    return out


def burst(requests, workers: int, tag: str, labels: list[str] | None = None) -> dict:
    """requests: list of (method, path, kwargs)；labels 用于按接口/用例分别统计。"""
    st = Stat()
    per: dict[str, Stat] = {}

    def one(method, path, kw, idx):
        target = per.setdefault(labels[idx] if labels else tag, Stat())
        t0 = time.perf_counter()
        try:
            c = thread_client(kw.pop("role", "student"), kw.pop("timeout", 15.0))
            r = c.request(method, path, **kw)
            try:
                body = r.json()
            except Exception:  # noqa: BLE001
                body = None
            st.add(t0, r.status_code, body)
            target.add(t0, r.status_code, body)
            return r.status_code, body
        except Exception as exc:  # noqa: BLE001
            st.add(t0, exc=exc)
            target.add(t0, exc=exc)
            return None, None

    fan_out([lambda m=m, p=p, k=dict(kw), i=i: one(m, p, k, i) for i, (m, p, kw) in enumerate(requests)], workers)
    s = st.summary()
    s["tag"] = tag
    if labels:
        s["by_label"] = {k: v.summary() for k, v in per.items()}
    return s


# --------------------------------------------------------------------------- 场景


def sc_read_flood(workers=80):
    """混合读：600 次并发读，看 5xx 与长尾。"""
    targets = [
        ("GET", "/api/resource/list", {"params": {"pageNum": 1, "pageSize": 10}}),
        ("GET", "/api/resource/list", {"params": {"sortBy": "hot", "pageNum": 1, "pageSize": 10}}),
        ("GET", "/api/resource/detail/1", {}),
        ("GET", "/api/resource/hot", {"params": {"limit": 5}}),
        ("GET", "/api/resource/search", {"params": {"keyword": "C语言", "pageNum": 1, "pageSize": 10}}),
        ("GET", "/api/post/list", {"params": {"pageNum": 1, "pageSize": 10}}),
        ("GET", "/api/banner/list", {}),
        ("GET", "/api/category/list", {}),
        ("GET", "/api/stats/overview", {}),
        ("GET", "/api/user/detail/2", {}),
    ]
    names = ["list", "list_hot", "detail", "hot", "search", "post_list", "banner", "category", "stats", "user_detail"]
    reqs, labels = [], []
    for i in range(600):
        name, (m, p, kw) = names[i % len(names)], targets[i % len(targets)]
        role = "admin" if ("/api/admin/" in p or "/api/stats/" in p) else "anon"
        labels.append(name)
        reqs.append((m, p, {**kw, "role": role}))
    return burst(reqs, workers, "read_flood", labels)


def sc_read_amplification(workers=200, n=200):
    """200 并发读同一资源详情：浏览量应该 +200，一条都不能丢。"""
    before = client("anon").get("/api/resource/detail/1").json()["data"]["viewCount"]
    reqs = [("GET", "/api/resource/detail/1", {"role": "anon"}) for _ in range(n)]
    s = burst(reqs, workers, "read_amplification")
    after = client("anon").get("/api/resource/detail/1").json()["data"]["viewCount"]
    s["view_count"] = {"before": before, "after": after, "delta": after - before, "expected": n}
    return s


def sc_double_click(workers=60):
    """同用户 60 并发点赞同一资源；再 60 并发取消。唯一键应只放行一次。"""
    rid = 5
    like_reqs = [("POST", f"/api/resource/like/{rid}", {}) for _ in range(workers)]
    s1 = burst(like_reqs, workers, "double_click.like")
    detail = client("anon").get(f"/api/resource/detail/{rid}").json()["data"]
    check = client("student").get(f"/api/resource/like/check/{rid}").json()["data"]
    unlike_reqs = [("DELETE", f"/api/resource/like/{rid}", {}) for _ in range(workers)]
    s2 = burst(unlike_reqs, workers, "double_click.unlike")
    check2 = client("student").get(f"/api/resource/like/check/{rid}").json()["data"]
    s1["like_count_after_add"] = detail["likeCount"]
    s1["liked_after_add"] = check
    s1["unlike"] = s2
    s1["liked_after_unlike"] = check2
    s1["like_count_final"] = client("anon").get(f"/api/resource/detail/{rid}").json()["data"]["likeCount"]
    return s1


def sc_toggle_storm(workers=64, iterations=20):
    """多账号对多目标高频 点赞/收藏/关注 开关（申请-取消循环），看计数漂移与残留。"""
    roles = ["student", "teacher", "admin"]
    likes = [("like", rid) for rid in (4, 5, 6, 7, 8)]
    favs = [("favorite", rid) for rid in (4, 5, 6, 7, 8)]
    follows = [("follow", uid) for uid in (2, 3, 5, 6)]
    targets = likes + favs + follows
    ops = []
    for it in range(iterations):
        for role in roles:
            for kind, target in targets:
                ops.append((role, kind, target, random.random() < 0.5))
    random.shuffle(ops)

    st = Stat()

    def one(role, kind, target, add):
        c = thread_client(role)
        t0 = time.perf_counter()
        try:
            if kind == "like":
                path, params = f"/api/resource/like/{target}", None
                method = "POST" if add else "DELETE"
            elif kind == "favorite":
                path = "/api/favorite/add" if add else "/api/favorite/remove"
                params = {"resourceId": target}
                method = "POST" if add else "DELETE"
            else:
                path = "/api/follow/add" if add else "/api/follow/remove"
                params = {"followedId": target}
                method = "POST" if add else "DELETE"
            r = c.request(method, path, params=params)
            try:
                body = r.json()
            except Exception:  # noqa: BLE001
                body = None
            st.add(t0, r.status_code, body)
        except Exception as exc:  # noqa: BLE001
            st.add(t0, exc=exc)

    fan_out([lambda r=r, k=k, i=i, a=a: one(r, k, i, a) for r, k, i, a in ops], workers)
    s = st.summary()
    s["ops"] = len(ops)
    def final_check(role, kind, target):
        c = thread_client(role)
        if kind == "like":
            r = c.get(f"/api/resource/like/check/{target}")
        elif kind == "favorite":
            r = c.get("/api/favorite/check", params={"resourceId": target})
        else:
            r = c.get("/api/follow/check", params={"followedId": target})
        return r.json().get("data")

    s["final_checks"] = {f"{role}/{kind}/{target}": final_check(role, kind, target)
                         for role in roles for kind, target in targets}
    s["resource_counters"] = {
        rid: {k: thread_client("anon").get(f"/api/resource/detail/{rid}").json()["data"][k]
              for k in ("likeCount", "favoriteCount")}
        for rid in (4, 5, 6, 7, 8)
    }
    s["user_counters"] = {
        uid: {k: (thread_client("student").get(f"/api/user/detail/{uid}").json().get("data") or {}).get(k)
              for k in ("followerCount", "followingCount")}
        for uid in (2, 3, 5, 6)
    }
    return s

def sc_network_jitter():
    """客户端超时/半截请求/直接断连，之后看服务是否还健康。"""
    st = Stat()

    def timed_get(timeout):
        c = client("anon", timeout=timeout)
        try:
            t0 = time.perf_counter()
            r = c.get("/api/resource/detail/1")
            st.add(t0, r.status_code, None)
        except Exception as exc:  # noqa: BLE001
            st.add(t0, exc=exc)
        finally:
            c.close()

    fan_out([lambda t=0.02: timed_get(t)] * 60 + [lambda t=0.003: timed_get(t)] * 40, 40)

    # 原始 socket：发半截请求后立刻断开
    raw_err = []
    host, port = BASE.split("//")[1].split(":")
    for _ in range(30):
        try:
            s = socket.create_connection((host, int(port)), timeout=2)
            s.sendall(b"POST /api/resource/create HTTP/1.1\r\nHost: x\r\nContent-Length: 9999\r\n\r\n{")
            s.close()
        except Exception as exc:  # noqa: BLE001
            raw_err.append(str(exc))
    s = st.summary()
    # 风暴后再做一次正常请求，服务必须还能干活
    ok = client("anon").get("/api/resource/list", params={"pageNum": 1, "pageSize": 5})
    s["healthy_after"] = ok.status_code == 200 and ok.json().get("code") == 200
    s["raw_socket_errors"] = raw_err[:3]
    return s


def sc_login_bruteforce(workers=60, n=400):
    """400 次错密码 + 30 次正确登录：看限流/锁定/信息泄露。"""
    reqs = []
    for i in range(n):
        reqs.append(("POST", "/api/auth/login", {"role": "anon", "json": {"username": "20240001", "password": f"wrong{i}"}}))
    for _ in range(30):
        reqs.append(("POST", "/api/auth/login", {"role": "anon", "json": {"username": "20240001", "password": "123456"}}))
    random.shuffle(reqs)
    s = burst(reqs, workers, "login_bruteforce")
    s["after_correct_login"] = client("anon").post(
        "/api/auth/login", json={"username": "20240001", "password": "123456"}
    ).json().get("code")
    return s


def sc_jwt_fuzz():
    """乱造 token：篡改、alg=none、过期、超长、空串。全部必须 401，不能 500。"""
    import base64

    def b64(o):
        return base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=")

    real = TOKENS["student"]
    h, p, sig = real.split(".")
    tampered_payload = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    tampered_payload["role"] = "admin"
    tampered = ".".join([h, b64(tampered_payload).decode(), sig])
    none_alg = ".".join([b64({"alg": "none", "typ": "JWT"}).decode(), p, ""])
    expired = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    expired["exp"] = 1
    expired_tok = ".".join([h, b64(expired).decode(), sig])

    variants = {
        "tampered_role": tampered,
        "alg_none": none_alg,
        "expired": expired_tok,
        "garbage": "not-a-token",
        "empty": "",
        "huge": "x" * 16384,
        "two_parts": h + "." + p,
    }
    out = {}
    for name, tok in variants.items():
        c = httpx.Client(base_url=BASE, timeout=10, headers={"Authorization": f"Bearer {tok}"})
        try:
            r = c.get("/api/auth/info")
            out[name] = {"http": r.status_code, "code": (r.json() or {}).get("code")}
        except Exception as exc:  # noqa: BLE001
            out[name] = {"error": type(exc).__name__}
        finally:
            c.close()
    # 无 Authorization 头
    r = httpx.get(BASE + "/api/auth/info", timeout=10)
    out["no_header"] = {"http": r.status_code, "code": (r.json() or {}).get("code")}
    return {"variants": out}


def sc_extreme_input():
    """超长/畸形输入：SQLi、路径穿越、超大分页、巨型 JSON。"""
    sqlis = ["' OR 1=1 --", "%' OR '1'='1", "1;DROP TABLE user", "\\x27 OR 1=1#"]
    long_kw = "A" * 5000
    cases = [
        ("GET", "/api/resource/list", {"params": {"keyword": long_kw}}),
        ("GET", "/api/resource/list", {"params": {"keyword": sqlis[0]}}),
        ("GET", "/api/resource/list", {"params": {"pageSize": 2147483647}}),
        ("GET", "/api/resource/list", {"params": {"pageNum": -2147483648}}),
        ("GET", "/api/resource/list", {"params": {"pageSize": -1}}),
        ("GET", "/api/resource/search", {"params": {"keyword": sqlis[3]}}),
        ("GET", "/api/post/list", {"params": {"tag": sqlis[1]}}),
        ("GET", "/api/resource/download/../../etc/passwd", {}),
        ("GET", "/api/resource/download/1%2F..%2F..%2Fwindows%2Fwin.ini", {}),
        ("POST", "/api/post/create", {"json": {"title": "x" * 100000, "content": "y" * 200000}}),
        ("POST", "/api/post/create", {"json": {"title": "t", "tags": json.dumps([f"t{i}" for i in range(2000)])}}),
        ("POST", "/api/post/create", {"content": b"{not json", "headers": {"content-type": "application/json"}}),
        ("POST", "/api/comment/add", {"params": {"resourceId": 1, "content": long_kw}}),
        ("GET", "/api/resource/detail/999999999999999999999", {}),
        ("GET", "/api/resource/list", {"params": {"keyword": "😀🔥💥" * 500}}),
    ]
    labels = [f"{m} {p}"[:60] for m, p, _ in cases]
    reqs = [(m, p, {**kw, "role": "student"}) for m, p, kw in cases]
    s = burst(reqs, 4, "extreme_input", labels)
    # 打完之后库必须还能用
    ok = client("anon").get("/api/resource/list", params={"pageNum": 1, "pageSize": 3})
    s["healthy_after"] = ok.status_code == 200 and ok.json().get("code") == 200
    return s


def sc_upload_flood(workers=20, n=20, size_kb=2048):
    """20 个 2MB 并发上传：内存/磁盘/句柄压力。"""
    blob = os.urandom(size_kb * 1024)
    st = Stat()

    def one(i):
        c = client("student", timeout=60)
        try:
            t0 = time.perf_counter()
            r = c.post(
                "/api/resource/create",
                data={"title": f"压测资源{i}", "categoryId": "1", "type": "document",
                      "description": "并发上传压测", "tags": '["压测"]'},
                files={"file": (f"stress-{i}.pdf", blob, "application/pdf")},
            )
            try:
                b = r.json()
            except Exception:  # noqa: BLE001
                b = None
            st.add(t0, r.status_code, b)
        except Exception as exc:  # noqa: BLE001
            st.add(t0, exc=exc)
        finally:
            c.close()

    fan_out([lambda i=i: one(i) for i in range(n)], workers)
    return st.summary()


def sc_pool_saturation(workers=200, n=400):
    """200 并发打 10 连接的池：看排队、超时、pool timeout。"""
    reqs = [("GET", "/api/resource/search", {"params": {"keyword": "Java", "pageNum": 1, "pageSize": 20}})
            for _ in range(n)]
    return burst(reqs, workers, "pool_saturation")


SCENARIOS = {
    "read": sc_read_flood,
    "amplify": sc_read_amplification,
    "double": sc_double_click,
    "toggle": sc_toggle_storm,
    "jitter": sc_network_jitter,
    "bruteforce": sc_login_bruteforce,
    "jwt": sc_jwt_fuzz,
    "extreme": sc_extreme_input,
    "upload": sc_upload_flood,
    "pool": sc_pool_saturation,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="all", choices=["all", *SCENARIOS])
    ap.add_argument("--workers", type=int, default=0, help="覆盖各场景默认并发")
    ap.add_argument("--out", default=str(Path(os.environ.get("TEMP", ".")) / "neushare_stress.json"))
    args = ap.parse_args()

    load_tokens()
    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    report = {}
    for name in names:
        fn = SCENARIOS[name]
        t0 = time.perf_counter()
        try:
            report[name] = fn(args.workers) if args.workers else fn()
        except Exception as exc:  # noqa: BLE001
            report[name] = {"fatal": f"{type(exc).__name__}: {exc}"}
        report[name]["elapsed_s"] = round(time.perf_counter() - t0, 1)
        print(f"[{name}] {json.dumps(report[name], ensure_ascii=False)[:600]}")

    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
