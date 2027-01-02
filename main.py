
import asyncio
import os
import re
import html
import threading
import time
import zipfile

from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urldefrag, urljoin, urlparse, unquote

import cloudscraper
from bs4 import BeautifulSoup
from ebooklib import epub

from telegram import Update
from telegram.request import HTTPXRequest
from telegram.ext import (
    Application,
    ContextTypes,
    MessageHandler,
    filters
)


# ============================================================
# 1. WEB SERVER CHO RENDER
# ============================================================

class SimpleHTTPRequestHandler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("Bot Truyen đang hoạt động!".encode("utf-8"))

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.end_headers()

    def log_message(self, format, *args):
        return


def run_web_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), SimpleHTTPRequestHandler)
    server.serve_forever()


# ============================================================
# 2. CẤU HÌNH BOT
# ============================================================

BOT_TOKEN = (
    os.getenv("BOT_TOKEN_TRUYEN")
    or os.getenv("BOT_TOKEN")
)

scraper = cloudscraper.create_scraper(
    browser={
        "browser": "chrome",
        "platform": "windows",
        "desktop": True
    }
)


# ============================================================
# 3. LẤY HTML WEBSITE
# ============================================================

def get_content(url, retries=3, delay=2):

    for attempt in range(retries):
        try:
            res = scraper.get(url, timeout=30)

            if res.status_code == 200:
                return BeautifulSoup(res.text, "lxml")

            print(f"[HTTP] {res.status_code}: {url}")

            if res.status_code in [403, 429, 503]:
                time.sleep(delay * (attempt + 1))

        except Exception as e:
            print(f"Lỗi kết nối lần {attempt + 1}: {e}")
            time.sleep(delay)

    return None


# ============================================================
# 4. NHẬN DIỆN PHIÊN NGOẠI VÀ SỐ CHƯƠNG
# ============================================================

def is_extra_chapter(name="", url=""):

    text = html.unescape(
        str(name or "") + " " + str(url or "")
    ).lower()

    text = unquote(text)

    markers = [
        "phiên ngoại",
        "phien ngoai",
        "phien-ngoai",
        "phien_ngoai",
        "ngoại truyện",
        "ngoại-truyện",
        "ngoai truyen",
        "ngoai-truyen",
        "ngoai_truyen",
        "extra",
        "fanwai",
        "番外"
    ]

    return any(marker in text for marker in markers)


def extract_chapter_number(name, url=""):

    name = html.unescape(str(name or "")).strip()
    path = unquote(urlparse(url).path)

    text = path + " " + name
    lower = text.lower()

    if any(x in lower for x in [
        "gioi-thieu",
        "giới thiệu",
        "van-an",
        "van an",
        "person"
    ]):
        return -1

    extra = is_extra_chapter(name, url)

    match = re.search(
        r"(?:chuong|chương|chapter|"
        r"phiên[\s_-]*ngoại|phien[\s_-]*ngoai|"
        r"ngoại[\s_-]*truyện|ngoai[\s_-]*truyen|"
        r"extra|fanwai)"
        r"[\s_\-/]*(\d+)",
        text,
        re.IGNORECASE
    )

    if match:
        number = int(match.group(1))
    else:
        match = re.search(r"\b(\d+)\b", name)

        if not match:
            if extra:
                return 100000
            return 999999

        number = int(match.group(1))

    if extra:
        return 100000 + number

    return number


# ============================================================
# 5. LẤY DANH SÁCH CHƯƠNG
# ============================================================

def get_chapters(url):

    soup = get_content(url)

    if not soup:
        print("KHÔNG LẤY ĐƯỢC HTML TRANG TRUYỆN")
        return [], "Truyện", None

    og_title = soup.find("meta", property="og:title")

    if og_title and og_title.get("content"):
        title = og_title["content"].strip()
    else:
        title_el = soup.select_one("h1") or soup.title
        title = (
            title_el.get_text(" ", strip=True)
            if title_el else "Truyện"
        )

    if "|" in title:
        title = title.split("|")[0].strip()

    cover_url = None

    og_img = (
        soup.find("meta", property="og:image")
        or soup.find("meta", property="twitter:image")
        or soup.find("meta", attrs={"name": "twitter:image:src"})
        or soup.find("meta", attrs={"itemprop": "image"})
    )

    if og_img and og_img.get("content"):
        cover_url = og_img["content"]

    if not cover_url:
        img_el = soup.select_one(
            ".entry-content img, "
            ".post-content img, "
            "article img, "
            ".wp-block-image img, "
            ".book img, "
            ".info-image img, "
            ".story-image img, "
            ".product-image img, "
            "img.cover, "
            ".detail img"
        )

        if img_el:
            cover_url = (
                img_el.get("data-src")
                or img_el.get("data-original")
                or img_el.get("src")
            )

    if cover_url:
        cover_url = urljoin(url, cover_url)

    found = {}

    base_host = (
        urlparse(url).hostname or ""
    ).lower().removeprefix("www.")

    story_slug = (
        unquote(urlparse(url).path)
        .strip("/")
        .split("/")[-1]
        .lower()
    )

    story_slug = re.sub(
        r"[^a-z0-9-]+", "-", story_slug
    ).strip("-")

    story_tokens = set(
        x for x in story_slug.split("-") if x
    )

    is_thaigo = "thaigo666.com" in base_host
    is_muahecove = "muahecove.com" in base_host

    print("[STORY] Website:", base_host)
    print("[STORY] Slug truyện:", story_slug)

    def matches_story_slug(path):

        if not story_tokens:
            return False

        path_tokens = set(
            x for x in re.split(r"[-_/]", path.lower())
            if x
        )

        return story_tokens.issubset(path_tokens)

    def add_chapter(raw_url, chapter_name=""):

        if not raw_url:
            return

        raw_url = html.unescape(
            str(raw_url)
        ).replace("\\/", "/").strip()

        raw_url = raw_url.strip("\"' <>")

        if not raw_url:
            return

        full_url = urldefrag(urljoin(url, raw_url))[0]
        parsed = urlparse(full_url)

        host = (
            parsed.hostname or ""
        ).lower().removeprefix("www.")

        path = unquote(parsed.path)
        path_lower = path.lower()

        if host != base_host:
            return

        is_main_chapter = bool(
            "/chuong/" in path_lower
            or re.search(
                r"(?:^|[-_/])chuong[-_/]?\d+",
                path_lower,
                re.IGNORECASE
            )
        )

        is_extra = is_extra_chapter(
            chapter_name, full_url
        )

        if is_thaigo:

            if is_main_chapter:
                if not matches_story_slug(path_lower):
                    return

            elif is_extra:
                if not matches_story_slug(path_lower):
                    return

            else:
                return

            is_extra = is_extra_chapter("", full_url)

            if not is_main_chapter and not is_extra:
                return

        else:
            if not is_main_chapter and not is_extra:
                return

        number = extract_chapter_number(
            chapter_name, full_url
        )

        if number == 999999 or number == -1:
            return

        if not chapter_name:
            chapter_name = path.rstrip("/").split("/")[-1]
            chapter_name = unquote(chapter_name)
            chapter_name = re.sub(
                r"[-_]+", " ", chapter_name
            )

        found[full_url] = {
            "name": chapter_name,
            "url": full_url,
            "number": number
        }

    # RIÊNG MUAHECOVE

    if is_muahecove:

        print("[MUAHECOVE] Đang tìm vùng danh sách chương...")

        selectors = [
            ".entry-content",
            ".post-content",
            ".entry",
            ".chapter-list",
            ".list-chapter",
            ".list-chapters",
            ".chapters",
            ".chapter",
            ".story-chapters",
            ".book-chapters",
            "article"
        ]

        containers = []

        for selector in selectors:
            for element in soup.select(selector):

                link_count = len(
                    element.find_all("a", href=True)
                )

                if link_count:
                    containers.append((link_count, element))

        selected_container = None

        if containers:
            containers.sort(
                key=lambda x: x[0],
                reverse=True
            )

            selected_container = containers[0][1]

            print(
                "[MUAHECOVE] Vùng được chọn:",
                selected_container.get("class"),
                "Số link:",
                containers[0][0]
            )

        if selected_container:
            for a in selected_container.find_all(
                "a", href=True
            ):
                add_chapter(
                    a.get("href"),
                    a.get_text(" ", strip=True)
                )
        else:
            print(
                "[MUAHECOVE] Không tìm thấy vùng danh sách chương."
            )

    else:

        for tag in soup.find_all(True):

            if tag.attrs is None:
                continue

            name = tag.get_text(" ", strip=True)

            for attr in [
                "href",
                "data-href",
                "data-url",
                "data-link"
            ]:

                value = tag.get(attr)

                if value:
                    add_chapter(value, name)

        raw_html = html.unescape(
            str(soup)
        ).replace("\\/", "/")

        patterns = [
            r"""(?:https?://[^"'<>\\\s]+)?/chuong/[^"'<>\\\s]+""",
            r"""(?:https?://[^"'<>\\\s]+)?/chuong-\d+[^"'<>\\\s]*""",
            r"""(?:https?://[^"'<>\\\s]+)?/phien-ngoai(?:/[^"'<>\\\s]+|[-_/][^"'<>\\\s]*)?""",
            r"""(?:https?://[^"'<>\\\s]+)?/ngoai-truyen(?:/[^"'<>\\\s]+|[-_/][^"'<>\\\s]*)?""",
            r"""(?:https?://[^"'<>\\\s]+)?/extra(?:/[^"'<>\\\s]+|[-_/][^"'<>\\\s]*)?""",
            r"""(?:https?://[^"'<>\\\s]+)?/[^"'<>\\\s]*phien-ngoai[-_/][^"'<>\\\s]*""",
            r"""(?:https?://[^"'<>\\\s]+)?/[^"'<>\\\s]*ngoai-truyen[-_/][^"'<>\\\s]*"""
        ]

        for pattern in patterns:

            links = re.findall(
                pattern, raw_html, re.IGNORECASE
            )

            for link in links:
                link = link.rstrip("),.;]}")
                add_chapter(link)

    chapters = list(found.values())

    chapters.sort(
        key=lambda x: (x["number"], x["url"])
    )

    main_numbers = sorted(
        set(
            c["number"]
            for c in chapters
            if 1 <= c["number"] < 100000
        )
    )

    extra_chapters = [
        c for c in chapters
        if c["number"] >= 100000
    ]

    extra_count = len(extra_chapters)

    if main_numbers:

        expected = set(
            range(1, max(main_numbers) + 1)
        )

        missing = sorted(
            expected - set(main_numbers)
        )

        print("================================")
        print("TRUYỆN:", title)
        print("TỔNG LINK CHƯƠNG:", len(chapters))
        print("SỐ CHƯƠNG CHÍNH:", len(main_numbers))
        print("SỐ PHIÊN NGOẠI:", extra_count)
        print("CHƯƠNG ĐẦU:", main_numbers[0])
        print("CHƯƠNG CUỐI:", main_numbers[-1])
        print("CHƯƠNG THIẾU:", missing)
        print("================================")

    else:

        print("================================")
        print("TRUYỆN:", title)
        print("KHÔNG TÌM THẤY CHƯƠNG CHÍNH")
        print("SỐ PHIÊN NGOẠI:", extra_count)
        print("================================")

    for c in chapters:
        print(c["number"], c["name"], c["url"])

    return chapters, title, cover_url


# ============================================================
# 6. LẤY TÊN CHƯƠNG
# ============================================================

def get_chapter_title(soup, fallback="", url=""):

    def clean_title(name):

        name = html.unescape(
            str(name or "")
        ).strip()

        name = re.sub(r"\s+", " ", name)

        name = re.sub(
            r"\s*[-|–—]\s*(Mê Truyện Chữ|MeTruyenChu|"
            r"metruyenchu\.org).*$",
            "",
            name,
            flags=re.IGNORECASE
        )

        return name.strip(" -|–—")

    def is_invalid_title(name):

        normalized = re.sub(
            r"\s+", " ", str(name or "")
        ).strip().lower()

        invalid_titles = {
            "danh sách chương",
            "danh sach chuong",
            "danh sách",
            "mục lục",
            "trang chủ",
            "bình luận",
            "đăng nhập",
            "đăng ký",
            "truyện",
        }

        return (
            not normalized
            or normalized in invalid_titles
            or len(normalized) >= 200
            or bool(re.search(
                r"đăng nhập|đăng ký|trang chủ|"
                r"bình luận|danh sách chương|"
                r"mê truyện chữ|metruyenchu",
                normalized,
                re.I
            ))
        )

    # RIÊNG METRUYENCHU.ORG

    hostname = (
        urlparse(url).hostname or ""
    ).lower().removeprefix("www.")

    if hostname == "metruyenchu.org":

        slug = unquote(
            urlparse(url).path.rstrip("/").split("/")[-1]
        )

        url_match = re.search(
            r"chuong[-_ ]*(\d+)",
            slug,
            re.I
        )

        expected_number = (
            int(url_match.group(1))
            if url_match else None
        )

        def extract_metruyenchu_title(text):

            text = html.unescape(
                str(text or "")
            )

            text = re.sub(
                r"\s+", " ", text
            ).strip()

            match = re.match(
                r"^Chương\s*(\d+)\s*[:：.\-–—]\s*(.+?)\s*$",
                text,
                re.I
            )

            if not match:
                return None

            number = int(match.group(1))
            title_text = match.group(2).strip()

            if not title_text:
                return None

            if (
                expected_number is not None
                and number != expected_number
            ):
                return None

            if len(title_text) > 180:
                return None

            return f"Chương {number}: {title_text}"

        specific_selectors = [
            "#chapter-title",
            ".chapter-title",
            ".title-chapter",
            ".reading-title",
            ".chapter-name",
            ".chapter-heading",
            ".entry-title",
            ".post-title",
            "article h1",
            "article h2",
            "h1",
            "h2",
            "h3"
        ]

        for selector in specific_selectors:

            for element in soup.select(selector):

                result = extract_metruyenchu_title(
                    element.get_text(" ", strip=True)
                )

                if result:
                    print(
                        "[METRUYENCHU] Tên chương từ selector:",
                        selector,
                        result
                    )
                    return result

        content_selectors = [
            "#chapter-content",
            "#chapter-c",
            ".chapter-content",
            ".reading-content",
            ".entry-content",
            ".text-left",
            ".box-chap",
            ".post-content",
            ".post-body",
            "article",
            "main"
        ]

        for selector in content_selectors:

            container = soup.select_one(selector)

            if not container:
                continue

            for element in container.find_all(
                ["h1", "h2", "h3", "h4", "p", "div"],
                recursive=True
            ):

                text = element.get_text(
                    " ",
                    strip=True
                )

                result = extract_metruyenchu_title(text)

                if result:
                    print(
                        "[METRUYENCHU] Tên chương từ nội dung:",
                        result
                    )
                    return result

            for text_node in container.find_all(
                string=True
            ):

                text = str(text_node).strip()

                result = extract_metruyenchu_title(text)

                if result:
                    print(
                        "[METRUYENCHU] Tên chương từ text:",
                        result
                    )
                    return result

        if url_match:

            number = url_match.group(1)

            chapter_name = re.sub(
                r"^chuong[-_ ]*\d+[-_ ]*",
                "",
                slug,
                flags=re.I
            )

            chapter_name = re.sub(
                r"[-_]+",
                " ",
                chapter_name
            ).strip()

            if chapter_name:
                result = (
                    f"Chương {number}: "
                    f"{chapter_name}"
                )
            else:
                result = f"Chương {number}"

            print(
                "[METRUYENCHU] Dùng tên từ URL:",
                result
            )

            return result

        fallback_clean = clean_title(fallback)

        if not is_invalid_title(fallback_clean):
            return fallback_clean

        return "Chương chưa rõ tên"

    # CÁC WEBSITE KHÁC: GIỮ NGUYÊN LOGIC CŨ

    specific_selectors = [
        "#chapter-title",
        ".chapter-title",
        ".title-chapter",
        ".reading-title",
        ".chapter-name",
        ".chapter-heading"
    ]

    for selector in specific_selectors:

        element = soup.select_one(selector)

        if element:

            name = clean_title(
                element.get_text(" ", strip=True)
            )

            if not is_invalid_title(name):
                return name

    og_title = soup.find(
        "meta",
        property="og:title"
    )

    if og_title and og_title.get("content"):

        name = clean_title(
            og_title["content"]
        )

        if not is_invalid_title(name):
            return name

    if soup.title:

        name = clean_title(
            soup.title.get_text(" ", strip=True)
        )

        if not is_invalid_title(name):
            return name

    for selector in [
        "article h1",
        "article h2",
        "h1",
        "h2"
    ]:

        for element in soup.select(selector):

            name = clean_title(
                element.get_text(" ", strip=True)
            )

            if not is_invalid_title(name):
                return name

    if url:

        slug = unquote(
            urlparse(url).path.rstrip("/").split("/")[-1]
        )

        match = re.search(
            r"(?:chuong|chapter)[-_ ]*(\d+)"
            r"(?:[-_ ]+(.*))?",
            slug,
            re.I
        )

        if match:

            number = match.group(1)

            chapter_name = re.sub(
                r"[-_]+",
                " ",
                match.group(2) or ""
            ).strip()

            if chapter_name:
                return (
                    f"Chương {number}: "
                    f"{chapter_name}"
                )

            return f"Chương {number}"

    fallback = clean_title(fallback)

    if not is_invalid_title(fallback):
        return fallback

    return "Chương chưa rõ tên"


# ============================================================
# 7. TẢI NỘI DUNG TỪNG CHƯƠNG
# ============================================================

def download_chap(url, fallback_name=""):

    soup = get_content(url)

    if not soup:
        print("[LỖI] Không tải được chương:", url)
        return None, fallback_name

    chapter_title = get_chapter_title(
        soup,
        fallback_name,
        url
    )

    print("[TÊN CHƯƠNG]", chapter_title)

    container = (
        soup.select_one("#chapter-content")
        or soup.select_one("#chapter-c")
        or soup.select_one(".chapter-content")
        or soup.select_one(".reading-content")
        or soup.select_one(".entry-content")
        or soup.select_one(".text-left")
        or soup.select_one(".box-chap")
        or soup.select_one(
            ".elementor-widget-theme-post-content"
        )
        or soup.select_one(".post-content")
        or soup.select_one("article")
        or soup.select_one(".post-body")
        or soup.body
    )

    if not container:
        container = soup

    for garbage in container.select(
        ".entry-header, "
        ".post-info, "
        ".breadcrumbs, "
        ".breadcrumb, "
        "nav, "
        "footer, "
        "header, "
        "script, "
        "style, "
        "form, "
        "aside"
    ):
        garbage.decompose()

    current_host = (
        urlparse(url).hostname or ""
    ).lower().removeprefix("www.")

    # ========================================================
    # XÓA QUẢNG CÁO RIÊNG CỦA METRUYENCHU.ORG
    # ========================================================

    if current_host == "metruyenchu.org":

        def normalize_promo_text(text):

            text = html.unescape(str(text or ""))

            text = re.sub(
                r"\s+",
                " ",
                text
            )

            return text.strip().lower()

        def is_promo_text(text):

            normalized = normalize_promo_text(text)

            # Dạng: Bạn đang đọc truyện...
            if "bạn đang đọc truyện" in normalized:
                return True

            # Dạng: Truyện được đăng tải duy nhất tại...
            if "truyện được đăng tải duy nhất tại" in normalized:
                return True

            # Dạng: Tên truyện bản Full tại trang metruyenchu.org.
            if (
                "bản full tại trang" in normalized
                and "metruyenchu.org" in normalized
            ):
                return True

            return False

        removed_count = 0

        # Xóa các đoạn quảng cáo nằm trong p, li, blockquote.

        for element in list(
            container.find_all(
                ["p", "li", "blockquote"]
            )
        ):

            if element.parent is None:
                continue

            text = element.get_text(
                " ",
                strip=True
            )

            if is_promo_text(text):

                print(
                    "[XÓA QUẢNG CÁO - BLOCK]",
                    text[:250]
                )

                element.decompose()
                removed_count += 1

        # Xóa quảng cáo nằm trong div riêng.

        for element in list(container.find_all("div")):

            if element.parent is None:
                continue

            text = element.get_text(
                " ",
                strip=True
            )

            if not is_promo_text(text):
                continue

            if element.find(
                ["p", "li", "blockquote", "div"]
            ):
                continue

            print(
                "[XÓA QUẢNG CÁO - DIV]",
                text[:250]
            )

            element.decompose()
            removed_count += 1

        # Xử lý quảng cáo nằm trong thẻ span hoặc a.

        for element in list(
            container.find_all(["span", "a"])
        ):

            if element.parent is None:
                continue

            text = element.get_text(
                " ",
                strip=True
            )

            if is_promo_text(text):

                print(
                    "[XÓA QUẢNG CÁO - INLINE]",
                    text[:250]
                )

                element.decompose()
                removed_count += 1

        # Xử lý text node quảng cáo còn sót.

        for text_node in list(
            container.find_all(string=True)
        ):

            if text_node.parent is None:
                continue

            if is_promo_text(str(text_node)):

                print(
                    "[XÓA QUẢNG CÁO - TEXT]",
                    str(text_node)[:250]
                )

                text_node.extract()
                removed_count += 1

        # Kiểm tra lại các phần tử nhỏ sau khi đã xóa.
        # Trường hợp câu quảng cáo được chia thành nhiều thẻ.

        for element in list(
            container.find_all(
                ["p", "li", "blockquote", "div"]
            )
        ):

            if element.parent is None:
                continue

            text = element.get_text(
                " ",
                strip=True
            )

            if not is_promo_text(text):
                continue

            if element.name == "div":

                child_blocks = element.find_all(
                    ["p", "li", "blockquote"],
                    recursive=True
                )

                if child_blocks:
                    continue

                if len(text) > 500:
                    continue

            print(
                "[XÓA QUẢNG CÁO - HTML]",
                text[:250]
            )

            element.decompose()
            removed_count += 1

        print(
            "[METRUYENCHU] Số phần tử quảng cáo đã xóa:",
            removed_count
        )

    # ========================================================
    # XÓA LINK DẪN ĐẾN CÁC CHƯƠNG CỦA TRUYỆN
    # ========================================================

    for a in list(container.find_all("a")):

        href = a.get("href", "")

        if not href:
            continue

        parsed = urlparse(urljoin(url, href))

        link_host = (
            parsed.hostname or ""
        ).lower().removeprefix("www.")

        path = unquote(parsed.path).lower()

        is_chapter_link = (
            link_host == current_host
            and (
                re.search(
                    r"(?:^|[-_/])chuong[-_/]?\d+",
                    path,
                    re.I
                )
                or "/chapter/" in path
                or re.search(
                    r"(?:^|[-_/])chapter[-_/]?\d+",
                    path,
                    re.I
                )
                or "phien-ngoai" in path
                or "phien_ngoai" in path
                or "ngoai-truyen" in path
                or "ngoai_truyen" in path
            )
        )

        if is_chapter_link:
            a.decompose()
        else:
            a.unwrap()

    content = container.decode_contents().strip()

    # ========================================================
    # XÓA QUẢNG CÁO CÒN SÓT TRONG HTML
    # ========================================================

    if current_host == "metruyenchu.org":

        # Xóa quảng cáo dạng:
        # Tên truyện bản Full tại trang metruyenchu.org.

        promo_patterns = [

            r"Truyện\s+được\s+đăng\s+tải\s+duy\s+nhất\s+tại"
            r".{0,500}?"
            r"(?:https?://)?(?:www\.)?metruyenchu\.org"
            r"[^\s<>\"']*",

            r"Bạn\s+đang\s+đọc\s+truyện"
            r".{0,300}?"
            r"bản\s+Full\s+tại\s+trang"
            r".{0,200}?"
            r"(?:https?://)?(?:www\.)?metruyenchu\.org"
            r"[^\s<>\"']*",

            r"[^<>]{0,250}?"
            r"bản\s+Full\s+tại\s+trang"
            r"[^<>]{0,100}?"
            r"metruyenchu\.org"
            r"[^<>]{0,50}"
        ]

        for pattern in promo_patterns:

            content = re.sub(
                pattern,
                "",
                content,
                flags=re.IGNORECASE | re.DOTALL
            )

        # Xóa cụm quảng cáo còn sót nếu URL bị tách.

        content = re.sub(
            r"Truyện\s+được\s+đăng\s+tải\s+duy\s+nhất\s+tại"
            r"[^<]{0,300}",
            "",
            content,
            flags=re.IGNORECASE
        )

        content = re.sub(
            r"Bạn\s+đang\s+đọc\s+truyện"
            r"[^<]{0,300}?"
            r"bản\s+Full\s+tại\s+trang"
            r"[^<]{0,200}",
            "",
            content,
            flags=re.IGNORECASE
        )

    # ========================================================
    # XÓA URL CHƯƠNG NẾU URL XUẤT HIỆN DƯỚI DẠNG VĂN BẢN
    # ========================================================

    if current_host:

        url_pattern = (
            r"https?://(?:www\.)?"
            + re.escape(current_host)
            + r"/[^\s<>\"']*"
        )

        def remove_plain_chapter_url(match):

            matched_url = match.group(0).rstrip(
                ".,;:!?)]}"
            )

            path = unquote(
                urlparse(matched_url).path
            ).lower()

            is_chapter_url = (
                re.search(
                    r"(?:^|[-_/])chuong[-_/]?\d+",
                    path,
                    re.I
                )
                or "/chapter/" in path
                or re.search(
                    r"(?:^|[-_/])chapter[-_/]?\d+",
                    path,
                    re.I
                )
                or "phien-ngoai" in path
                or "ngoai-truyen" in path
            )

            if is_chapter_url:
                return ""

            return match.group(0)

        content = re.sub(
            url_pattern,
            remove_plain_chapter_url,
            content,
            flags=re.IGNORECASE
        )

    content = content.strip()

    if not content:
        print("[NỘI DUNG RỖNG]", url)
        return None, chapter_title

    print(
        "[NỘI DUNG] Đã lấy",
        len(content),
        "ký tự:",
        chapter_title
    )

    return content, chapter_title


# ============================================================
# 8. TẠO EPUB
# ============================================================

def create_epub_file(
    chapters,
    results,
    title,
    cover_url
):

    book = epub.EpubBook()

    book.set_identifier(
        "truyen_" + re.sub(r"\W+", "", title)
    )

    book.set_title(title)
    book.set_language("vi")

    if cover_url:

        try:

            img_res = scraper.get(
                cover_url, timeout=15
            )

            if img_res.status_code == 200:

                book.set_cover(
                    "cover.jpg",
                    img_res.content
                )

                print("Đã thiết lập ảnh bìa thành công!")

        except Exception as e:
            print("Lỗi tải ảnh bìa:", e)

    chapters_list = []

    for i, c in enumerate(chapters):

        content = results.get(i)

        if not content:
            continue

        chap = epub.EpubHtml(
            title=c["name"],
            file_name=f"chap_{i + 1}.xhtml",
            lang="vi"
        )

        chap.content = (
            f"<h2>{html.escape(c['name'])}</h2>"
            f"{content}"
        )

        book.add_item(chap)
        chapters_list.append(chap)

    if not chapters_list:
        return None, 0

    book.toc = tuple(chapters_list)
    book.spine = ["nav"] + chapters_list

    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())

    safe_title = re.sub(
        r'[\\/*?:"<>|]',
        "",
        title
    ).strip() or "Truyen"

    file_out = safe_title + ".epub"

    epub.write_epub(file_out, book)

    return file_out, len(chapters_list)


# ============================================================
# 9. XỬ LÝ TIN NHẮN TELEGRAM
# ============================================================

async def handle_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    if not update.message:
        return

    message_text = update.message.text or ""

    url_match = re.findall(
        r"https?://[^\s]+",
        message_text
    )

    if not url_match:
        return

    status = await update.message.reply_text(
        "⏳ Đang kết nối và quét danh sách chương..."
    )

    story_url = url_match[0].rstrip(".,)")

    chapters, title, cover_url = await asyncio.to_thread(
        get_chapters, story_url
    )

    if not chapters:

        await status.edit_text(
            "❌ Không tìm thấy chương nào. "
            "Hãy kiểm tra lại đường dẫn truyện."
        )

        return

    await status.edit_text(
        f"📚 {title}\n"
        f"✅ Tìm thấy {len(chapters)} chương.\n"
        f"⏳ Đang tải nội dung..."
    )

    results = {}

    for i, c in enumerate(chapters):

        content, actual_name = await asyncio.to_thread(
            download_chap,
            c["url"],
            c["name"]
        )

        results[i] = content

        if actual_name:
            c["name"] = actual_name

        print(f"[CHƯƠNG {i + 1}] {c['name']}")

        if i % 5 == 0 or i == len(chapters) - 1:

            pct = int(
                ((i + 1) / len(chapters)) * 100
            )

            try:
                await status.edit_text(
                    f"📚 {title}\n"
                    f"⏳ Đang tải: {pct}%\n"
                    f"({i + 1}/{len(chapters)})"
                )
            except Exception:
                pass

        await asyncio.sleep(1.2)

    success_count = sum(
        1 for value in results.values()
        if value
    )

    print(
        "TẢI THÀNH CÔNG:",
        success_count,
        "/",
        len(chapters)
    )

    if success_count == 0:

        await status.edit_text(
            "❌ Không tải được nội dung chương nào."
        )

        return

    file_out, total = await asyncio.to_thread(
        create_epub_file,
        chapters,
        results,
        title,
        cover_url
    )

    if not file_out:

        await status.edit_text(
            "❌ Không thể tạo file EPUB."
        )

        return

    # UPLOAD EPUB

    file_size_mb = None
    upload_start = time.monotonic()

    try:

        print(
            "[UPLOAD] Bắt đầu kiểm tra file EPUB:",
            file_out
        )

        if not os.path.isfile(file_out):
            raise FileNotFoundError(
                f"Không tìm thấy file EPUB: {file_out}"
            )

        file_size = os.path.getsize(file_out)
        file_size_mb = file_size / (1024 * 1024)

        print(
            f"[UPLOAD] Dung lượng: "
            f"{file_size:,} bytes "
            f"({file_size_mb:.2f} MB)"
        )

        if file_size <= 0:
            raise ValueError(
                "File EPUB có dung lượng 0 byte."
            )

        print("[UPLOAD] Đang kiểm tra cấu trúc EPUB...")

        with zipfile.ZipFile(file_out, "r") as epub_zip:
            bad_member = epub_zip.testzip()

        if bad_member:
            raise ValueError(
                f"EPUB lỗi tại thành phần: {bad_member}"
            )

        print("[UPLOAD] Kiểm tra EPUB OK.")

        await status.edit_text(
            f"⬆️ Đang gửi file EPUB...\n"
            f"📦 Dung lượng: {file_size_mb:.2f} MB\n"
            f"⏳ Vui lòng chờ..."
        )

        print("[UPLOAD] Bắt đầu truyền file lên Telegram.")

        upload_start = time.monotonic()

        with open(file_out, "rb") as f:

            await asyncio.wait_for(
                update.message.reply_document(
                    document=f,
                    filename=os.path.basename(file_out),
                    caption=(
                        f"✅ Hoàn tất: {title}\n"
                        f"📖 Đã tải thành công {total}/"
                        f"{len(chapters)} chương.\n"
                        f"📚 Chương đã được sắp xếp tăng dần."
                    ),
                    read_timeout=300,
                    write_timeout=300,
                    connect_timeout=60,
                    pool_timeout=60
                ),
                timeout=600
            )

        elapsed = time.monotonic() - upload_start

        print(
            f"[UPLOAD] Gửi thành công sau {elapsed:.1f} giây."
        )

        await status.delete()

    except asyncio.TimeoutError:

        elapsed = time.monotonic() - upload_start

        print("================================")
        print("[UPLOAD TIMEOUT] Quá 600 giây.")
        print("[UPLOAD TIMEOUT] Dung lượng:", file_size_mb, "MB")
        print("[UPLOAD TIMEOUT] Thời gian:", f"{elapsed:.1f} giây")
        print("================================")

        try:

            size_text = (
                f"{file_size_mb:.2f} MB"
                if file_size_mb is not None
                else "không xác định"
            )

            await status.edit_text(
                "❌ Gửi EPUB bị quá thời gian chờ.\n"
                f"📦 Dung lượng: {size_text}\n"
                "B kiểm tra log Render nhé."
            )

        except Exception as status_error:
            print("[STATUS ERROR]", status_error)

    except Exception as e:

        elapsed = time.monotonic() - upload_start

        print("================================")
        print("[UPLOAD ERROR]", type(e).__name__)
        print("[UPLOAD ERROR MESSAGE]", str(e))
        print("[UPLOAD ERROR] Dung lượng:", file_size_mb, "MB")
        print("[UPLOAD ERROR] Thời gian:", f"{elapsed:.1f} giây")
        print("================================")

        try:

            size_text = (
                f"{file_size_mb:.2f} MB"
                if file_size_mb is not None
                else "không xác định"
            )

            await status.edit_text(
                "❌ Gửi EPUB thất bại.\n"
                f"📦 Dung lượng: {size_text}\n"
                f"⚠️ Lỗi: {str(e)[:1000]}"
            )

        except Exception as status_error:
            print("[STATUS ERROR]", status_error)

    finally:

        if file_out and os.path.exists(file_out):

            try:
                os.remove(file_out)
                print("[FILE] Đã xóa file EPUB tạm.")

            except Exception as e:
                print("[FILE DELETE ERROR]", e)


# ============================================================
# 10. KHỞI ĐỘNG BOT
# ============================================================

def main():

    if not BOT_TOKEN:
        print("❌ Lỗi: Thiếu BOT_TOKEN!")
        return

    threading.Thread(
        target=run_web_server,
        daemon=True
    ).start()

    upload_request = HTTPXRequest(
        connection_pool_size=4,
        connect_timeout=60,
        read_timeout=300,
        write_timeout=300,
        pool_timeout=60,
        media_write_timeout=300
    )

    polling_request = HTTPXRequest(
        connection_pool_size=2,
        connect_timeout=30,
        read_timeout=60,
        write_timeout=30,
        pool_timeout=30
    )

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .request(upload_request)
        .get_updates_request(polling_request)
        .build()
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_message
        )
    )

    print("BOT ĐANG KHỞI ĐỘNG...")

    app.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
