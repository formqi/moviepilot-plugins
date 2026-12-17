"""Read only public, series-specific metadata. Never follow redirects with a key."""

import json
import re
import time
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup


def generic(text):
    return not text or bool(
        re.fullmatch(
            r"(?:第\s*\d+\s*[集话期]|(?:episode|ep|e|s\d+e)?\s*\d+)", text.strip(), re.I
        )
    )


def useful(s):
    return bool(
        s
        and len(s.strip()) >= 15
        and re.search("[一-鿿]", s)
        and not re.search("暂无.{0,10}简介|帮助我们完善|尚无简介|暂无剧情|暂无介绍", s)
    )


def page(url):
    r = requests.get(url, timeout=(4, 10), allow_redirects=False)
    dest = r.headers.get("Location", "")
    match = re.fullmatch(
        r"https://www.themoviedb.org/(tv/\d+/season/\d+|movie/\d+)\?language=zh-CN", url
    )
    if match:
        slug = (
            match[1].replace("/season/", r"-[^/?]+/season/")
            if match[1].startswith("tv/")
            else match[1] + r"-[^/?]+"
        )
    if (
        match
        and r.status_code in (301, 302)
        and re.fullmatch(rf"/{slug}\?language=zh-CN", dest)
    ):
        r = requests.get(
            "https://www.themoviedb.org" + dest, timeout=(4, 10), allow_redirects=False
        )
    if r.status_code != 200:
        raise ValueError("HTTP " + str(r.status_code))
    return BeautifulSoup(r.content, "html.parser")


def tmdb(series, season):
    sid = series["ProviderIds"]["Tmdb"]
    if not str(sid).isdigit():
        return {}
    soup = page(f"https://www.themoviedb.org/tv/{sid}/season/{season}?language=zh-CN")
    if not soup.title or not soup.title.text.startswith(series["Name"] + ":"):
        return {}
    data = {}
    for row in soup.select("div.episode"):
        a = row.select_one('h3 a[href*="/episode/"]')
        if not a:
            continue
        m = re.search(rf"/season/{season}/episode/(\d+)(?:\?|$)", a["href"])
        if not m:
            continue
        plot = next(
            (p.get_text(strip=True) for p in row.select("p") if useful(p.text)), ""
        )
        img = row.select_one("img.backdrop")
        src = img.get("src", "") if img else ""
        data[int(m[1])] = (
            a.get_text(strip=True),
            plot,
            re.sub("/w227_and_h127_face/", "/w780/", src),
        )
    return data


def iqiyi(series, season):
    if season != 1:
        return {}
    url = series["ProviderIds"].get("Official Website", "")
    if not re.fullmatch(r"https?://www\.iqiyi\.com/a_\w+\.html", url):
        return {}
    soup = page(url.replace("http:", "https:"))
    name = series["Name"]
    if not soup.title or not soup.title.text.startswith(name + "-"):
        return {}
    data = {}
    for match in re.finditer(r'"epsodelist"\s*:\s*', str(soup)):
        for x in json.JSONDecoder().raw_decode(str(soup)[match.end() :])[0]:
            n = int(x["order"])
            if re.sub(r"\s", "", x.get("shortTitle", "")) != name + f"第{n}集":
                continue
            data[n] = (
                x.get("subtitle") or "",
                x.get("description") or "",
                (x.get("imageUrl") or "").replace("http:", "https:"),
            )
    return data


class Guide:
    base = "https://www.tvzn.com"

    def __init__(self, series, season):
        self.links = {}
        self.name = name = series["Name"]
        if season != 1 or not re.fullmatch("[一-鿿]{2,20}", name):
            return
        sid = series["ProviderIds"].get("Tmdb")
        if not sid:
            return
        s = page(self.base + "/search.aspx?keyword=" + quote(name))
        roots = {
            a["href"]
            for a in s.select("a[href]")
            if a.get_text(strip=True) == name and re.fullmatch("/[0-9]+/", a["href"])
        }
        if len(roots) != 1:
            return
        root = roots.pop()
        s = page(self.base + root)
        text = s.get_text(strip=True)
        if not s.title or not s.title.text.startswith(name + "剧情介绍"):
            return
        year = re.search(r"\((\d{4})\)", series.get("Path", ""))
        cast = {
            a["Name"]
            for a in series.get("People", [])
            if a.get("Type") == "Actor" and len(a["Name"]) > 1
        }
        if (
            not year
            or not re.search(year[1] + r"\s*年", text)
            or sum(a in text for a in cast) < 2
        ):
            return
        self.root = root
        self.pages = set()
        self.read(s)

    def read(self, s):
        for a in s.select("a[href]"):
            if not re.fullmatch(self.root + r"juqingjieshao/\d+\.html", a["href"]):
                continue
            m = re.fullmatch(
                r"(?:" + re.escape(self.name) + r")?第\s*(\d+)\s*集(.*)",
                a.get_text(strip=True),
            )
            if m:
                self.links[int(m[1])] = (
                    a["href"],
                    m[2].replace("剧情介绍", "").strip(),
                )

    def episode(self, n):
        if not hasattr(self, "root"):
            return ("", "", "")
        num = (n - 1) // 6 + 1
        if n not in self.links and num not in self.pages:
            self.pages.add(num)
            self.read(
                page(
                    self.base
                    + self.root
                    + "juqingjieshao"
                    + (str(num) if num > 1 else "")
                    + ".html"
                )
            )
        if n not in self.links:
            return ("", "", "")
        path, title = self.links[n]
        time.sleep(0.7)
        soup = page(self.base + path)
        if not soup.title or not soup.title.text.startswith(
            self.name + f"第{n}集剧情介绍"
        ):
            return ("", "", "")
        paragraphs = [
            x.get_text(strip=True)
            for x in soup.select(".episode__body p")
            if useful(x.text)
        ]
        img = soup.find("img", alt=self.name + f"第{n}集剧照")
        return (
            title,
            "".join(paragraphs[:2])[:500].rsplit("。", 1)[0]
            + ("。" if paragraphs else ""),
            img.get("src", "") if img else "",
        )


def picture(url):
    if not re.fullmatch(
        r"https://(?:pic\d+\.iqiyipic\.com|media\.themoviedb\.org|tvzn-episode-images-1344514045\.cos\.ap-guangzhou\.myqcloud\.com)/[a-zA-Z0-9_./-]+\.jpg",
        url,
    ):
        return None
    with requests.get(url, stream=True, timeout=8, allow_redirects=False) as r:
        if r.status_code != 200:
            return None
        data = r.raw.read(5_000_001)
        if (
            3000 < len(data) <= 5_000_000
            and data.startswith(b"\xff\xd8")
            and data.endswith(b"\xff\xd9")
        ):
            return data
