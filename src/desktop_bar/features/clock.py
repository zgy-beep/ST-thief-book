# -*- coding: utf-8 -*-
"""时钟伪装皮的天气数据。

数据源优先级：
1. 中国天气网（d1.weather.com.cn，国内直连、无需代理、无需 Key）
2. Open-Meteo（国际城市 / 国内源失败时兜底，可能依赖代理）

设计约束：
- 只用标准库（urllib），不引入 requests；
- 请求在后台 daemon 线程里跑，绝不阻塞 tkinter 主循环；
- 10 分钟缓存、失败后 60 秒内不重试，取不到就由调用方回退固定文案；
- 设置 ST_THIEF_OFFLINE=1 可完全关掉网络（测试用）。
"""

import json
import os
import threading
import time
import urllib.parse
import tkinter as tk
from tkinter import simpledialog

from .base import LiveFeature, make_menu
from .net import HTTP_TIMEOUT, open_url
from ..themes import CLOCK_WEATHER

OFFLINE = os.environ.get("ST_THIEF_OFFLINE") == "1"

# (id, 显示名, 纬度, 经度, 中国天气网城市代码)
CLOCK_CITIES = (
    ("beijing", "北京", 39.9042, 116.4074, "101010100"),
    ("shanghai", "上海", 31.2304, 121.4737, "101020100"),
    ("guangzhou", "广州", 23.1291, 113.2644, "101280101"),
    ("shenzhen", "深圳", 22.5431, 114.0579, "101280601"),
    ("chengdu", "成都", 30.5728, 104.0668, "101270101"),
    ("hangzhou", "杭州", 30.2741, 120.1551, "101210101"),
    ("chongqing", "重庆", 29.5630, 106.5516, "101040100"),
    ("wuhan", "武汉", 30.5928, 114.3055, "101200101"),
    ("xian", "西安", 34.3416, 108.9398, "101110101"),
    ("nanjing", "南京", 32.0603, 118.7969, "101190101"),
    ("tianjin", "天津", 39.3434, 117.3616, "101030100"),
    ("suzhou", "苏州", 31.2989, 120.5853, "101190401"),
)

DEFAULT_CITY = {"name": "北京", "lat": 39.9042, "lon": 116.4074, "code": "101010100"}

# WMO 天气代码 → 中文短描述（Open-Meteo 用）
WMO_TEXT = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "雾", 48: "雾凇",
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨",
    56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "阵雨", 82: "强阵雨",
    85: "阵雪", 86: "阵雪",
    95: "雷阵雨", 96: "雷暴冰雹", 99: "雷暴冰雹",
}

CN_WEATHER_URL = "http://d1.weather.com.cn/sk_2d/{code}.html"
CN_REFERER = "http://www.weather.com.cn/weather1d/{code}.shtml"
CN_SEARCH_URL = "http://toy1.weather.com.cn/search?cityname={name}"
WEATHER_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat:.4f}&longitude={lon:.4f}"
    "&current=temperature_2m,relative_humidity_2m,weather_code"
    "&timezone=auto"
)
GEOCODE_URL = (
    "https://geocoding-api.open-meteo.com/v1/search"
    "?name={name}&count=1&language=zh&format=json"
)

def _clean_code(value):
    """中国天气网城市代码固定 9 位数字；景点等其它代码直接判无效。"""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if isinstance(value, str):
        value = value.strip()
        if len(value) == 9 and value.isdigit():
            return value
    return None


def _city(name, lat=None, lon=None, code=None):
    return {"name": name, "lat": lat, "lon": lon, "code": _clean_code(code)}


def find_city(value):
    """把 id / 中文名 / 配置 dict 统一成 {'name','lat','lon','code'}。

    dict 里的 name 命中预置城市时优先用预置项，顺带给旧配置补上城市代码。
    """
    if isinstance(value, dict):
        preset = find_city(value.get("name"))
        if preset:
            return preset
        name = value.get("name")
        lat, lon = value.get("lat"), value.get("lon")
        code = _clean_code(value.get("code"))
        has_coords = (isinstance(lat, (int, float)) and not isinstance(lat, bool)
                      and isinstance(lon, (int, float)) and not isinstance(lon, bool))
        if isinstance(name, str) and name.strip() and (code or has_coords):
            return _city(name.strip()[:40], lat if has_coords else None,
                         lon if has_coords else None, code)
        return None

    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    if not key:
        return None
    for city_id, city_name, lat, lon, code in CLOCK_CITIES:
        if key in (city_id.lower(), city_name.lower()):
            return _city(city_name, lat, lon, code)
    code = _clean_code(key)
    if code:
        return _city(code, code=code)
    return None


def _search_cn_city(name):
    """中国天气网城市搜索：返回第一个有效城市代码，国内直连。"""
    try:
        url = CN_SEARCH_URL.format(name=urllib.parse.quote(name))
        raw = open_url(url, prefer_direct=True, headers={"Referer": "http://www.weather.com.cn/"})
        text = raw.decode("utf-8", "ignore").strip()
        start, end = text.find("["), text.rfind("]")
        if start < 0 or end <= start:
            return None
        for item in json.loads(text[start:end + 1]):
            parts = str(item.get("ref") or "").split("~")
            if len(parts) < 3:
                continue
            code = _clean_code(parts[0])
            city_name = parts[2].strip()
            if code and city_name:
                return _city(city_name, code=code)
    except Exception as err:
        print(f"[Clock] 国内城市搜索失败: {err}", flush=True)
    return None


def _geocode(name):
    """Open-Meteo 地理编码：给国外城市用，可能依赖代理。"""
    try:
        url = GEOCODE_URL.format(name=urllib.parse.quote(name))
        data = json.loads(open_url(url).decode("utf-8"))
        results = data.get("results") or []
        if not results:
            return None
        first = results[0]
        return _city(first.get("name") or name, first["latitude"], first["longitude"])
    except Exception as err:
        print(f"[Clock] 城市解析失败: {err}", flush=True)
        return None


def resolve_city(name):
    """预置 → 中国天气网搜索 → Open-Meteo 地理编码。"""
    preset = find_city(name)
    if preset:
        return preset
    if OFFLINE or not isinstance(name, str) or not name.strip():
        return None
    query = name.strip()[:40]
    return _search_cn_city(query) or _geocode(query)


class ClockWeather:
    """按城市缓存实时天气。current() 永不阻塞，首次调用返回 None 让调用方先显示兜底文案。"""

    TTL = 600
    RETRY_AFTER_FAILURE = 60

    def __init__(self):
        self._lock = threading.Lock()
        self._cache = {}          # key -> (expire_at, payload)
        self._inflight = set()
        self._fail_until = 0.0

    @staticmethod
    def _key(city):
        if city.get("code"):
            return ("cn", city["code"])
        return (round(float(city["lat"]), 3), round(float(city["lon"]), 3))

    def current(self, city):
        """返回 {'text': '晴 12°C   湿度 35%', 'offset': 28800}；无缓存/离线返回 None。"""
        if OFFLINE:
            return None
        city = find_city(city)
        if not city:
            return None
        key = self._key(city)
        now = time.time()
        with self._lock:
            cached = self._cache.get(key)
            if cached and cached[0] > now:
                return cached[1]
            if key in self._inflight or now < self._fail_until:
                return None
            self._inflight.add(key)
        threading.Thread(target=self._fetch, args=(key, city), daemon=True).start()
        return None

    def _fetch(self, key, city):
        payload = None
        try:
            payload = self._request(city)
        except Exception as err:
            print(f"[Clock] 天气获取失败: {err}", flush=True)
        with self._lock:
            self._inflight.discard(key)
            if payload is None:
                self._fail_until = time.time() + self.RETRY_AFTER_FAILURE
            else:
                self._cache[key] = (time.time() + self.TTL, payload)

    @classmethod
    def _request(cls, city):
        if city.get("code"):
            try:
                return cls._request_cn(city)
            except Exception as err:
                print(f"[Clock] 国内天气源失败，回退 Open-Meteo: {err}", flush=True)
        return cls._request_open_meteo(city)

    @staticmethod
    def _request_cn(city):
        code = city["code"]
        raw = open_url(
            CN_WEATHER_URL.format(code=code),
            prefer_direct=True,
            headers={"Referer": CN_REFERER.format(code=code)},
        )
        text = raw.decode("utf-8", "ignore").strip()
        if "=" not in text:
            raise ValueError("响应缺少 dataSK")
        return ClockWeather._parse_cn(text.split("=", 1)[1].strip().rstrip(";"))

    @staticmethod
    def _parse_cn(payload):
        """解析中国天气网 dataSK JSON。"""
        data = json.loads(payload)
        temp = data.get("temp")
        if temp in (None, ""):
            raise ValueError("响应缺少 temp")
        desc = data.get("weather") or "多云"
        text = f"{desc} {round(float(temp))}°C"

        humidity = str(data.get("SD") or "").strip().rstrip("%")
        if humidity.isdigit():
            text += f"   湿度 {humidity}%"
        # 中国统一 UTC+8
        return {"text": text, "offset": 8 * 3600}

    @staticmethod
    def _request_open_meteo(city):
        if city.get("lat") is None or city.get("lon") is None:
            raise ValueError("城市缺少经纬度")
        url = WEATHER_URL.format(lat=float(city["lat"]), lon=float(city["lon"]))
        data = json.loads(open_url(url).decode("utf-8"))

        current = data.get("current") or {}
        temp = current.get("temperature_2m")
        if temp is None:
            raise ValueError("响应缺少 temperature_2m")
        humidity = current.get("relative_humidity_2m")
        code = current.get("weather_code")
        desc = WMO_TEXT.get(int(code), "多云") if code is not None else "多云"

        text = f"{desc} {round(float(temp))}°C"
        if humidity is not None:
            text += f"   湿度 {round(float(humidity))}%"
        offset = data.get("utc_offset_seconds")
        return {
            "text": text,
            "offset": int(offset) if isinstance(offset, (int, float)) and not isinstance(offset, bool) else None,
        }


class ClockFeature(LiveFeature):
    """时钟皮：秒级时间 + 城市时区 + 实时天气 + 城市切换。"""

    key = 'clock'
    default_config = {'clockCity': dict(DEFAULT_CITY)}

    _weather = None

    @classmethod
    def defaults(cls):
        return {'clockCity': dict(DEFAULT_CITY)}

    @classmethod
    def validate(cls, saved):
        city = find_city(saved.get('clockCity'))
        return {'clockCity': city} if city else {}

    @classmethod
    def weather(cls):
        if cls._weather is None:
            cls._weather = ClockWeather()
        return cls._weather

    def city(self):
        return find_city(self.bar.config.get('clockCity')) or DEFAULT_CITY

    def city_names(self):
        return [item[1] for item in CLOCK_CITIES]

    def set_city(self, value):
        """切换城市（预置名 / id / 自定义 dict），立即持久化并刷新。"""
        city = find_city(value)
        if not city:
            self.bar.flash_hint(f"没找到城市：{value}")
            return False
        self.bar.config['clockCity'] = city
        self.bar._save_config()
        self.weather().current(city)
        if self.bar.is_boss_key and self.bar._boss_style().get('live') == 'clock':
            self.bar._update_display()
        self.bar.flash_hint(f"🕒 时钟城市: {city['name']}")
        return True

    def warmup(self):
        self.weather().current(self.city())

    def render(self):
        city = self.city()
        weather = self.weather().current(city)
        offset = weather.get('offset') if weather else None
        # 有天气响应就按城市时区走，没有就退回本机时间（秒级刷新不受影响）
        now = time.gmtime(time.time() + offset) if offset is not None else time.localtime()
        weekday = '一二三四五六日'[now.tm_wday]
        return {
            'branch': f"{now.tm_hour:02d}:{now.tm_min:02d}:{now.tm_sec:02d}",
            'text': f"周{weekday} {now.tm_mon:02d}/{now.tm_mday:02d}   {(weather or {}).get('text') or CLOCK_WEATHER}",
            'right': city['name'],
        }

    def menu(self):
        menu = make_menu(self.bar)
        current = self.city()
        for _city_id, city_name, _lat, _lon, _code in CLOCK_CITIES:
            mark = '✓ ' if city_name == current['name'] else '   '
            menu.add_command(
                label=f"{mark}{city_name}",
                command=self.bar._cmd(lambda n=city_name: self.set_city(n)),
            )
        menu.add_separator()
        menu.add_command(label='输入其他城市...', command=self.bar._cmd(self.open_dialog))
        return menu

    def open_dialog(self):
        name = simpledialog.askstring(
            '时钟城市', '输入城市名（中文或英文，如：长沙 / Tokyo）:',
            parent=self.bar.root,
        )
        if not name or not name.strip():
            return
        query = name.strip()
        self.bar.flash_hint(f"🔎 正在查询 {query} ...")

        def done(city):
            if not city:
                self.bar.flash_hint(f"没找到城市：{query}（检查网络或换个写法）")
                return
            self.set_city(city)

        def worker():
            city = resolve_city(query)
            try:
                self.bar.root.after(0, lambda: done(city))
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def settings_row(self, parent):
        """设置面板里的「时钟城市」下拉 + 其他城市输入。"""
        row = tk.Frame(parent, bg='#1c1e22')
        tk.Label(row, text='时钟城市:', font=self.bar.font_main,
                 bg='#1c1e22', fg='#cccccc').pack(side=tk.LEFT, padx=(0, 6))
        current = self.city()
        names = self.city_names()
        if current['name'] not in names:
            names.append(current['name'])
        var = tk.StringVar(value=current['name'])
        opt = tk.OptionMenu(row, var, *names, command=lambda name: self.set_city(name))
        opt.configure(bg='#252526', fg='#4ec9b0', bd=0, highlightthickness=0,
                      activebackground='#094771', activeforeground='#ffffff',
                      font=self.bar.font_main)
        opt['menu'].configure(bg='#1e1e1e', fg='#cccccc', font=self.bar.font_main,
                              activebackground='#094771', activeforeground='#ffffff')
        opt.pack(side=tk.LEFT)

        def pick_other():
            name = simpledialog.askstring(
                '时钟城市', '输入城市名（中文或英文，如：长沙 / Tokyo）:',
                parent=row.winfo_toplevel(),
            )
            if not name or not name.strip():
                return
            query = name.strip()
            self.bar.flash_hint(f"🔎 正在查询 {query} ...")

            def done(city):
                if not city:
                    self.bar.flash_hint(f"没找到城市：{query}（检查网络或换个写法）")
                    return
                if not row.winfo_exists():
                    return
                var.set(city['name'])
                opt['menu'].add_command(
                    label=city['name'],
                    command=lambda: var.set(city['name']),
                )
                self.set_city(city)

            def worker():
                city = resolve_city(query)
                try:
                    self.bar.root.after(0, lambda: done(city))
                except Exception:
                    pass

            threading.Thread(target=worker, daemon=True).start()

        tk.Button(row, text='其他...', command=pick_other,
                  bg='#333333', fg='#cccccc', bd=0, padx=8, pady=2,
                  cursor='hand2').pack(side=tk.LEFT, padx=(6, 0))
        return row
