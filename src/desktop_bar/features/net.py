# -*- coding: utf-8 -*-
"""通用网络通道：代理回退、JSONP 拆壳。

天气（中国天气网 / Open-Meteo）、榜单、歌词都用这里，避免各写一套。
"""

import json
import os
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
HTTP_TIMEOUT = 4


def json_slice(text):
    """有些音乐接口会套一层 JSONP / 前置脚本，截出大括号部分再解析。"""
    raw = str(text or '').strip()
    start, end = raw.find('{'), raw.rfind('}')
    if start < 0 or end <= start:
        raise ValueError('返回体不是 JSON')
    return json.loads(raw[start:end + 1])


def _proxy_candidates():
    """按可用性排序的代理候选：注册表（v2rayN 等）优先，其次环境变量。"""
    found = []

    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            server = str(winreg.QueryValueEx(key, "ProxyServer")[0])
        for part in server.split(";"):
            part = part.strip()
            if "=" in part:
                part = part.split("=", 1)[1].strip()
            if part and "://" not in part:
                part = "http://" + part
            if part:
                found.append(part)
    except Exception:
        pass

    try:
        env = urllib.request.getproxies()
        for name in ("https", "http"):
            value = env.get(name)
            if value and "\n" not in value and "\r" not in value:
                found.append(value)
    except Exception:
        pass

    unique = []
    for item in found:
        if item not in unique:
            unique.append(item)
    return unique


def _request(url, headers=None):
    request_headers = {"User-Agent": UA}
    if headers:
        request_headers.update(headers)
    return urllib.request.Request(url, headers=request_headers)


def open_url(url, timeout=HTTP_TIMEOUT, prefer_direct=False, headers=None):
    """依次尝试通道：国内源优先直连，国际源优先代理；全失败抛最后一个异常。"""
    if prefer_direct:
        candidates = [None] + _proxy_candidates()
    else:
        candidates = _proxy_candidates() or [None]

    last_error = None
    for proxy in candidates:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})
        opener = urllib.request.build_opener(handler)
        try:
            with opener.open(_request(url, headers), timeout=timeout) as response:
                return response.read()
        except Exception as err:
            last_error = err
    raise last_error if last_error else OSError("没有可用的网络通道")
