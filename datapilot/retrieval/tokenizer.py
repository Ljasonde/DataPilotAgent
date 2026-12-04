import re
from functools import lru_cache

import jieba


_WORDS = re.compile(r"[a-zA-Z0-9]+|[\u3400-\u9fff]+")
_IDENTIFIER = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|$)|[A-Z]?[a-z]+|[A-Z]+|\d+")
_ALIASES = {
    "payment": ("付费", "订单"), "refund": ("退款",), "login": ("登录",),
    "user": ("玩家",), "channel": ("渠道",), "guild": ("公会",), "server": ("区服", "服务器"),
}


@lru_cache(maxsize=1024)
def tokenize(text: str) -> tuple[str, ...]:
    terms = []
    for word in _WORDS.findall(text):
        if word.isascii():
            for part in _IDENTIFIER.findall(word):
                token = part.lower()
                terms.append(token)
                terms.extend(_ALIASES.get(token, ()))
        else:
            terms.extend(jieba.cut_for_search(word, HMM=False))
    return tuple(terms)
