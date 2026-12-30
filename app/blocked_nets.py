"""봇 서버 대역 차단 — 2026-12-30 사용자님 "싱가포르 봇 차단해줘".

왜
--
애널리틱스 실시간의 절반이 싱가포르(화면 1280x1200, 체류 0초)였다. 접속 기록을 보니
전부 텐센트 클라우드(AS132203) 서버였다 — 이틀 동안 IP 1,032개를 바꿔 가며 들어왔고,
검색 유입·클릭 기록은 0건이었다. 진짜 브라우저를 돌리는 봇이라 UA 로는 못 거른다.

나라(싱가포르)가 아니라 이 회사의 서버 대역만 막는다. 싱가포르의 실제 방문자,
네이버·구글·빙 같은 검색 로봇은 이 대역에 없어서 그대로 들어온다.

대역은 blocked_nets.txt 한 곳에 있다. 끄려면 .env 에 BLOCK_NETS=0.
"""
import ipaddress
import os
from bisect import bisect_right
from pathlib import Path

_FILE = Path(__file__).with_name("blocked_nets.txt")
_BODY = ("자동 프로그램 접속이 많은 서버 대역이라 막아 두었습니다. "
         "잘못 막혔다면 help@tdtd.io 로 알려 주세요.\n"
         "Blocked: automated traffic from this network. Contact help@tdtd.io\n").encode("utf-8")


def _load(path=_FILE):
    """{4: (시작들, 끝들), 6: (…)} — 겹치지 않게 합쳐 정렬해 두고 이분 탐색한다."""
    nets = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            nets.append(ipaddress.ip_network(line))
    out = {}
    for v in (4, 6):
        merged = sorted(ipaddress.collapse_addresses([n for n in nets if n.version == v]))
        out[v] = ([int(n.network_address) for n in merged],
                  [int(n.broadcast_address) for n in merged])
    return out


_TABLE = _load()


def is_blocked(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return False                       # 모르는 주소는 막지 않는다
    addr = getattr(addr, "ipv4_mapped", None) or addr
    starts, ends = _TABLE[addr.version]
    i = bisect_right(starts, int(addr)) - 1
    return i >= 0 and int(addr) <= ends[i]


class BlockNetsMiddleware:
    """가장 바깥에 둔다 — 막을 요청에 DB·글꼴 만들기까지 시키지 않는다."""

    def __init__(self, app):
        self.app = app
        self.on = os.getenv("BLOCK_NETS", "1") != "0"

    async def __call__(self, scope, receive, send):
        if self.on and scope.get("type") == "http" and scope.get("path") != "/robots.txt":
            # X-Real-IP 는 nginx 가 $remote_addr 로 덮어쓴다. X-Forwarded-For 는 방문자가
            # 앞에 아무 값이나 붙일 수 있어 여기서는 보지 않는다.
            real = dict(scope.get("headers") or ()).get(b"x-real-ip", b"").decode("latin-1")
            if real and is_blocked(real):
                await send({"type": "http.response.start", "status": 403, "headers": [
                    (b"content-type", b"text/plain; charset=utf-8"),
                    (b"content-length", str(len(_BODY)).encode()),
                    (b"cache-control", b"no-store"),
                    (b"x-robots-tag", b"noindex")]})
                await send({"type": "http.response.body",
                            "body": b"" if scope.get("method") == "HEAD" else _BODY})
                return
        await self.app(scope, receive, send)
