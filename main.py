
import asyncio
import os
import re
import html
import threading
import time
from io import BytesIO

from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import (
    urldefrag, urljoin, urlparse, unquote
)

import cloudscraper
from bs4 import BeautifulSoup
from ebooklib import epub
from PIL import Image

from telegram import Update
from telegram.ext import (
    Application,
    ContextTypes,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest


# ============================================================
# 1. WEB SERVER CHO RENDER
# ============================================================

class SimpleHTTPRequestHandler(BaseHTTPRequestHandler):

    def do_GET(self):
        body = "Bot Truyen đang hoạt động!".encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format, *args):
        return


def log(*args):
    print(*args, flush=True)


def run_web_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(
        ("0.0.0.0", port),
        SimpleHTTPRequestHandler
    )
    log("[WEB] Server chạy tại port", port)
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

REQUEST_TIMEOUT = 35
CHAPTER_DELAY = 1.2
MAX_UPLOAD_TIMEOUT = 600


# ============================================================
# 3. LẤY HTML WEBSITE
# ============================================================

def get_content(url, retries=3, delay=2):

    for attempt in range(retries):
        try:
            res = scraper.get(url, timeout=REQUEST_TIMEOUT)

            if res.status_code == 200:
                res.encoding = (
                    res.apparent_encoding or res.encoding
                )
                return BeautifulSoup(res.text, "lxml")

            log(f"[HTTP] {res.status_code}: {url}")

            if res.status_code in (403, 429, 503):
                time.sleep(delay * (attempt + 1))

        except Exception as e:
            log(
                f"[FETCH ERROR] Lần {attempt + 1}: "
                f"{type(e).__name__}: {e}"
            )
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
        "番外",
    ]

    return any(marker in text for marker in markers)


def extract_chapter_number(name, url=""):

    name = html.unescape(str(name or "")).strip()
    path = unquote(urlparse(url).path)
    text = path + " " + name

    if any(x in text.lower() for x in [
        "gioi-thieu", "giới thiệu",
        "van-an", "van an", "person"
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
        # HỖ TRỢ WORDPRESS.COM: quyen-luyen-phu-thanh-c1
        match = re.search(
            r"(?:^|[-_/])c(\d+)(?:[-_/]|$)",
            path,
            re.IGNORECASE
        )

        if match:
            number = int(match.group(1))
        else:
            match = re.search(r"\b(\d+)\b", name)

            if not match:
                return 100000 if extra else 999999

            number = int(match.group(1))

    return 100000 + number if extra else number


# ============================================================
# 5. HÀM LỌC LINK CHƯƠNG
# ============================================================

def is_muahecove(url):
    host = (urlparse(url).hostname or "").lower()
    return host.endswith("muahecove.com")


def is_thaigo(url):
    host = (urlparse(url).hostname or "").lower()
    return host.endswith("thaigo666.com")


def is_wordpress_com(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "wordpress.com" or host.endswith(".wordpress.com")


def is_update_link(anchor):

    own_text = anchor.get_text(" ", strip=True).lower()

    update_words = [
        "chương mới cập nhật",
        "chuong moi cap nhat",
        "mới cập nhật",
        "moi cap nhat",
        "latest chapter",
        "new chapter",
    ]

    if any(word in own_text for word in update_words):
        return True

    current = anchor

    for _ in range(4):
        current = current.parent

        if not current or not getattr(current, "get", None):
            break

        classes = " ".join(current.get("class", []))
        element_id = str(current.get("id", ""))
        marker = (classes + " " + element_id).lower()

        if re.search(
            r"latest|update|new-chapter|recent|"
            r"chapter-update|last-chapter",
            marker
        ):
            return True

        parent_text = current.get_text(" ", strip=True).lower()

        if len(parent_text) <= 120 and any(
            word in parent_text for word in update_words
        ):
            return True

    return False


def chapter_looks_valid(name, path):

    text = (str(name or "") + " " + str(path or "")).lower()

    if is_extra_chapter(name, path):
        return True

    return bool(re.search(
        r"(chuong|chương|chapter)[\s_\-/]*\d+",
        text,
        re.IGNORECASE
    ))


def get_chapters(url):

    soup = get_content(url)

    if not soup:
        log("[ERROR] Không lấy được HTML trang truyện")
        return [], "Truyện", None

    parsed_story = urlparse(url)

    story_host = (
        parsed_story.hostname or ""
    ).lower().removeprefix("www.")

    story_slug = (
        parsed_story.path.rstrip("/").split("/")[-1].lower()
    )

    # WordPress.com thường rút gọn slug chương.
    # Lấy 4 phần đầu của slug truyện để đối chiếu.
    story_slug_parts = story_slug.split("-")

    wordpress_c_prefix = (
        "-".join(story_slug_parts[:4])
        if len(story_slug_parts) >= 4
        else story_slug
    )

    wordpress_story = is_wordpress_com(url)

    log("[STORY HOST]", story_host)
    log("[STORY SLUG]", story_slug)

    if wordpress_story:
        log("[WORDPRESS C PREFIX]", wordpress_c_prefix)

    # Tên truyện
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

    # Ảnh bìa
    cover_url = None

    og_img = (
        soup.find("meta", property="og:image")
        or soup.find("meta", property="twitter:image")
        or soup.find(
            "meta",
            attrs={"name": "twitter:image:src"}
        )
        or soup.find(
            "meta",
            attrs={"itemprop": "image"}
        )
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

    # --------------------------------------------------------
    # QUÉT LINK CHƯƠNG
    # --------------------------------------------------------

    found = {}

    def add_chapter(raw_url, chapter_name="", anchor=None):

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

        if host != story_host:
            return

        path = unquote(parsed.path)
        path_lower = path.lower()
        name = html.unescape(str(chapter_name or "")).strip()

        # ----------------------------------------------------
        # FIX 1: MUAHECOVE
        # Bỏ link "Chương mới cập nhật".
        # ----------------------------------------------------

        if is_muahecove(url) and anchor is not None:
            if is_update_link(anchor):
                log("[SKIP UPDATE LINK]", name, full_url)
                return

        # ----------------------------------------------------
        # FIX 2: THAIGO666
        # Chỉ nhận URL WordPress có slug truyện hiện tại.
        # ----------------------------------------------------

        if is_thaigo(url):

            if not path_lower.startswith("/20"):
                pass
            else:
                slug = path_lower.rstrip("/").split("/")[-1]

                allowed_prefix = story_slug + "-"

                if not slug.startswith(allowed_prefix):
                    return

                if not re.search(
                    r"-(chuong|chapter)-\d+$",
                    slug
                ) and not re.search(
                    r"-(phien-ngoai|ngoai-truyen|extra)"
                    r"[-_]\d+$",
                    slug
                ):
                    return

        # ----------------------------------------------------
        # FIX 3: WORDPRESS.COM DẠNG -c1, -c2...
        #
        # Ví dụ:
        # /2020/06/08/quyen-luyen-phu-thanh-c1/
        #
        # Chỉ nhận link:
        # - Cùng website WordPress.com
        # - Có dạng đường dẫn ngày tháng
        # - Slug bắt đầu bằng tiền tố truyện hiện tại
        # - Kết thúc bằng -c + số chương
        #
        # Không nhận tùy tiện chương của truyện khác.
        # ----------------------------------------------------

        is_wordpress_c_main = False

        if wordpress_story:

            chapter_slug = (
                path_lower.rstrip("/").split("/")[-1]
            )

            dated_path = bool(re.match(
                r"^/\d{4}/\d{1,2}/\d{1,2}/",
                path_lower
            ))

            is_wordpress_c_main = (
                dated_path
                and chapter_slug.startswith(
                    wordpress_c_prefix + "-"
                )
                and bool(re.search(
                    r"-c\d+$",
                    chapter_slug
                ))
            )

            if is_wordpress_c_main:
                log("[WORDPRESS C FOUND]", chapter_slug)

        # ----------------------------------------------------
        # NHẬN DIỆN CÁC DẠNG URL CHƯƠNG
        # ----------------------------------------------------

        is_extra = is_extra_chapter(name, full_url)

        is_old_main = (
            "/chuong/" in path_lower
            or bool(re.search(
                r"/chuong[-_/]\d+",
                path_lower
            ))
        )

        is_wordpress_main = bool(re.search(
            r"/\d{4}/\d{1,2}/\d{1,2}/"
            r"[^/]*-(chuong|chapter)-\d+",
            path_lower
        ))

        is_generic_chapter = chapter_looks_valid(
            name,
            path
        )

        # Muahecove có thể dùng URL chương nằm dưới /truyen/.
        is_muahe_chapter = (
            is_muahecove(url)
            and is_generic_chapter
            and path.rstrip("/") != parsed_story.path.rstrip("/")
        )

        if not (
            is_old_main
            or is_wordpress_main
            or is_wordpress_c_main
            or is_extra
            or is_muahe_chapter
        ):
            return

        number = extract_chapter_number(name, full_url)

        if number in (999999, -1):
            return

        if not name:
            name = unquote(path.rstrip("/").split("/")[-1])
            name = re.sub(r"[-_]+", " ", name)

        found[full_url] = {
            "name": name,
            "url": full_url,
            "number": number,
        }

    # --------------------------------------------------------
    # QUÉT THẺ HTML
    # --------------------------------------------------------

    for tag in soup.find_all(True):

        name = tag.get_text(" ", strip=True)

        for attr in [
            "href",
            "data-href",
            "data-url",
            "data-link",
        ]:
            value = tag.get(attr)

            if value:
                add_chapter(value, name, tag)

    # --------------------------------------------------------
    # QUÉT HTML THÔ
    #
    # Không quét regex trên Muahecove vì có thể lấy lại link
    # "Chương mới cập nhật" đã loại ở bước quét thẻ.
    # --------------------------------------------------------

    if not is_muahecove(url):

        raw_html = html.unescape(
            str(soup)
        ).replace("\\/", "/")

        patterns = [
            r"""(?:https?://[^"'<>\\\s]+)?/chuong/[^"'<>\\\s]+""",

            r"""(?:https?://[^"'<>\\\s]+)?/chuong-\d+[^"'<>\\\s]*""",

            r"""(?:https?://[^"'<>\\\s]+)?/\d{4}/\d{1,2}/\d{1,2}/[^"'<>\\\s]*-(?:chuong|chapter)-\d+[^"'<>\\\s]*""",

            # WordPress.com dạng quyen-luyen-phu-thanh-c1
            r"""(?:https?://[^"'<>\\\s]+)?/\d{4}/\d{1,2}/\d{1,2}/[^"'<>\\\s]*-c\d+[^"'<>\\\s]*""",

            r"""(?:https?://[^"'<>\\\s]+)?/phien-ngoai(?:/[^"'<>\\\s]+|[-_/][^"'<>\\\s]*)?""",

            r"""(?:https?://[^"'<>\\\s]+)?/ngoai-truyen(?:/[^"'<>\\\s]+|[-_/][^"'<>\\\s]*)?""",

            r"""(?:https?://[^"'<>\\\s]+)?/extra(?:/[^"'<>\\\s]+|[-_/][^"'<>\\\s]*)?""",
        ]

        for pattern in patterns:
            for link in re.findall(
                pattern,
                raw_html,
                re.IGNORECASE
            ):
                link = link.rstrip("),.;]}")
                add_chapter(link)

    # --------------------------------------------------------
    # SẮP XẾP CHƯƠNG
    # --------------------------------------------------------

    chapters = list(found.values())

    chapters.sort(
        key=lambda x: (
            x["number"],
            x["url"]
        )
    )

    main_numbers = sorted(set(
        c["number"]
        for c in chapters
        if 1 <= c["number"] < 100000
    ))

    extra_count = sum(
        1 for c in chapters
        if c["number"] >= 100000
    )

    log("================================")
    log("TRUYỆN:", title)
    log("TỔNG LINK:", len(chapters))
    log("CHƯƠNG CHÍNH:", len(main_numbers))
    log("PHIÊN NGOẠI:", extra_count)

    if main_numbers:
        missing = sorted(
            set(range(1, max(main_numbers) + 1))
            - set(main_numbers)
        )
        log("CHƯƠNG ĐẦU:", main_numbers[0])
        log("CHƯƠNG CUỐI:", main_numbers[-1])
        log("CHƯƠNG THIẾU:", missing)

    log("================================")

    for c in chapters:
        log(c["number"], c["name"], c["url"])

    return chapters, title, cover_url


# ============================================================
# 6. LẤY TÊN CHƯƠNG
# ============================================================

def get_chapter_title(soup, fallback=""):

    selectors = [
        "h1.entry-title",
        ".entry-title",
        ".chapter-title",
        ".chapter-name",
        ".post-title",
        "article h1",
        "article h2",
        "h1",
        "h2",
    ]

    for selector in selectors:
        element = soup.select_one(selector)

        if not element:
            continue

        name = element.get_text(" ", strip=True)

        if (
            name
            and len(name) < 200
            and not re.search(
                r"đăng nhập|bình luận|trang chủ",
                name,
                re.I
            )
        ):
            return html.unescape(name).strip()

    og_title = soup.find(
        "meta",
        property="og:title"
    )

    if og_title and og_title.get("content"):
        name = html.unescape(
            og_title["content"]
        ).strip()

        if name:
            return name

    if soup.title:
        name = soup.title.get_text(" ", strip=True)

        if name:
            return html.unescape(name).strip()

    return fallback or "Chương chưa rõ tên"


# ============================================================
# 7. TẢI NỘI DUNG CHƯƠNG
# ============================================================

def download_chap(url, fallback_name=""):

    soup = get_content(url)

    if not soup:
        log("[CHAPTER ERROR] Không tải được:", url)
        return None, fallback_name

    chapter_title = get_chapter_title(
        soup,
        fallback_name
    )

    log("[TÊN CHƯƠNG]", chapter_title)

    container = (
        soup.select_one(".entry-content")
        or soup.select_one(".reading-content")
        or soup.select_one(".text-left")
        or soup.select_one(".box-chap")
        or soup.select_one(
            ".elementor-widget-theme-post-content"
        )
        or soup.select_one(".post-content")
        or soup.select_one(".chapter-content")
        or soup.select_one("#chapter-c")
        or soup.select_one("article")
        or soup.select_one(".post-body")
        or soup.body
        or soup
    )

    for garbage in container.select(
        ".entry-header, .post-info, .breadcrumbs, "
        ".breadcrumb, nav, footer, header, script, "
        "style, form, aside"
    ):
        garbage.decompose()

    content = container.decode_contents().strip()

    if not content:
        content = str(container)

    if not content or not content.strip():
        log("[NỘI DUNG RỖNG]", url)
        return None, chapter_title

    log(
        "[NỘI DUNG] Đã lấy",
        len(content),
        "ký tự:",
        chapter_title
    )

    return content, chapter_title


# ============================================================
# 8. ẢNH BÌA KINDLE - CHUYỂN ẢNH THẬT SANG JPEG
# ============================================================

def download_cover_jpeg(cover_url):

    if not cover_url:
        return None

    try:
        response = scraper.get(
            cover_url,
            timeout=30
        )

        if response.status_code != 200:
            log("[COVER] HTTP", response.status_code)
            return None

        if len(response.content) < 100:
            log("[COVER] Ảnh quá nhỏ hoặc không hợp lệ")
            return None

        image = Image.open(BytesIO(response.content))
        image.load()

        if (
            image.mode in ("RGBA", "LA")
            or (
                image.mode == "P"
                and "transparency" in image.info
            )
        ):
            rgba = image.convert("RGBA")
            background = Image.new(
                "RGB",
                rgba.size,
                "white"
            )
            background.paste(
                rgba,
                mask=rgba.getchannel("A")
            )
            image = background
        else:
            image = image.convert("RGB")

        image.thumbnail(
            (1800, 2400),
            Image.Resampling.LANCZOS
        )

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=90,
            optimize=True
        )

        jpeg_data = output.getvalue()

        log(
            "[COVER] Đã chuyển JPEG:",
            len(jpeg_data),
            "bytes"
        )

        return jpeg_data

    except Exception as e:
        log(
            "[COVER ERROR]",
            type(e).__name__,
            str(e)
        )
        return None


# ============================================================
# 9. TẠO FILE EPUB
# ============================================================

def create_epub_file(
    chapters,
    results,
    title,
    cover_url
):

    book = epub.EpubBook()

    safe_identifier = re.sub(
        r"\W+",
        "",
        title,
        flags=re.UNICODE
    ) or "truyen"

    book.set_identifier("truyen_" + safe_identifier)
    book.set_title(title)
    book.set_language("vi")

    cover_jpeg = download_cover_jpeg(cover_url)

    if cover_jpeg:
        try:
            book.set_cover(
                "cover.jpg",
                cover_jpeg,
                create_page=True
            )
            log("[COVER] Đã thêm ảnh bìa và cover page")
        except Exception as e:
            log("[COVER ERROR] Không thêm được ảnh bìa:", e)

    css = """
    @charset "UTF-8";
    body {
        font-family: serif;
        line-height: 1.6;
        margin: 5%;
        text-align: justify;
    }
    h1, h2, h3 {
        text-align: center;
        page-break-after: avoid;
    }
    p {
        text-indent: 1.5em;
        margin: 0 0 0.8em 0;
    }
    """

    style = epub.EpubItem(
        uid="style_default",
        file_name="style/default.css",
        media_type="text/css",
        content=css.encode("utf-8")
    )
    book.add_item(style)

    chapters_list = []

    for i, c in enumerate(chapters):

        content = results.get(i)

        if not content:
            continue

        chap = epub.EpubHtml(
            title=c["name"],
            file_name=f"chap_{i + 1:04d}.xhtml",
            lang="vi"
        )

        chap.content = (
            f"<h2>{html.escape(c['name'])}</h2>"
            f"{content}"
        )

        chap.add_item(style)
        book.add_item(chap)
        chapters_list.append(chap)

    if not chapters_list:
        return None, 0

    book.toc = tuple(chapters_list)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav"] + chapters_list

    safe_title = re.sub(
        r'[\\/*?:"<>|]',
        "",
        title
    ).strip() or "Truyen"

    file_out = safe_title + ".epub"

    epub.write_epub(file_out, book)

    file_size = os.path.getsize(file_out)

    log("[EPUB] Đã tạo:", file_out)
    log(
        "[EPUB] Dung lượng:",
        round(file_size / 1024 / 1024, 2),
        "MB"
    )

    return file_out, len(chapters_list)


# ============================================================
# 10. XỬ LÝ TIN NHẮN TELEGRAM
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

    story_url = url_match[0].rstrip(".,!?)")
    file_out = None

    try:

        chapters, title, cover_url = await asyncio.to_thread(
            get_chapters,
            story_url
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

            log(f"[CHƯƠNG {i + 1}] {c['name']}")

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

            await asyncio.sleep(CHAPTER_DELAY)

        success_count = sum(
            1 for value in results.values()
            if value
        )

        log(
            "[DOWNLOAD] Thành công:",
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

        file_size = os.path.getsize(file_out)

        log(
            "[UPLOAD] Chuẩn bị gửi:",
            file_out,
            round(file_size / 1024 / 1024, 2),
            "MB"
        )

        await status.edit_text(
            "⬆️ Đang gửi file EPUB...\n"
            "Vui lòng chờ, file có thể mất vài phút."
        )

        upload_started = time.monotonic()

        try:
            with open(file_out, "rb") as f:

                await update.message.reply_document(
                    document=f,
                    filename=file_out,
                    caption=(
                        f"✅ Hoàn tất: {title}\n"
                        f"📖 Đã tải thành công {total}/"
                        f"{len(chapters)} chương.\n"
                        f"📚 Chương chính và phiên ngoại "
                        f"đã được sắp xếp."
                    ),
                    connect_timeout=60,
                    read_timeout=120,
                    write_timeout=MAX_UPLOAD_TIMEOUT,
                    pool_timeout=60
                )

            elapsed = time.monotonic() - upload_started

            log(
                "[UPLOAD] Thành công sau",
                round(elapsed, 1),
                "giây"
            )

            await status.delete()

        except Exception as e:

            elapsed = time.monotonic() - upload_started

            log(
                "[UPLOAD ERROR]",
                type(e).__name__,
                str(e)
            )
            log(
                "[UPLOAD] Thời gian trước khi lỗi:",
                round(elapsed, 1),
                "giây"
            )

            try:
                await status.edit_text(
                    "❌ Tạo EPUB xong nhưng gửi Telegram thất bại.\n"
                    f"📦 Dung lượng: "
                    f"{round(file_size / 1024 / 1024, 2)} MB\n"
                    f"⏱ Thời gian: {round(elapsed, 1)} giây\n"
                    f"⚠️ Lỗi: {type(e).__name__}: {str(e)[:250]}\n"
                    "Bạn gửi mình đoạn Render Logs có dòng "
                    "[UPLOAD ERROR] nhé."
                )
            except Exception:
                pass

    except Exception as e:

        log(
            "[BOT ERROR]",
            type(e).__name__,
            str(e)
        )

        try:
            await status.edit_text(
                "❌ Có lỗi trong quá trình xử lý:\n"
                f"{type(e).__name__}: {str(e)[:500]}"
            )
        except Exception:
            pass

    finally:

        if file_out and os.path.exists(file_out):
            try:
                os.remove(file_out)
                log("[CLEANUP] Đã xóa EPUB tạm.")
            except Exception as e:
                log("[CLEANUP ERROR]", e)


# ============================================================
# 11. KHỞI ĐỘNG BOT
# ============================================================

def main():

    if not BOT_TOKEN:
        log("❌ Thiếu BOT_TOKEN_TRUYEN hoặc BOT_TOKEN!")
        return

    threading.Thread(
        target=run_web_server,
        daemon=True
    ).start()

    telegram_request = HTTPXRequest(
        connection_pool_size=8,
        connect_timeout=60,
        read_timeout=120,
        write_timeout=MAX_UPLOAD_TIMEOUT,
        pool_timeout=60,
        media_write_timeout=MAX_UPLOAD_TIMEOUT
    )

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .request(telegram_request)
        .build()
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_message
        )
    )

    log("BOT ĐANG KHỞI ĐỘNG...")

    app.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
