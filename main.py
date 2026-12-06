
import asyncio
import os
import re
import html
import threading
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urldefrag, urljoin, urlparse, unquote

import cloudscraper
from bs4 import BeautifulSoup
from ebooklib import epub
from telegram import Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters


# ============================================================
# WEB SERVER CHO RENDER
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
# CẤU HÌNH
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN_TRUYEN") or os.getenv("BOT_TOKEN")

scraper = cloudscraper.create_scraper(
    browser={
        "browser": "chrome",
        "platform": "windows",
        "desktop": True
    }
)

REQUEST_DELAY = 1.2


# ============================================================
# LẤY HTML
# ============================================================

def get_content(url, retries=3, delay=2):

    for attempt in range(retries):
        try:
            res = scraper.get(url, timeout=30)

            if res.status_code == 200:
                return BeautifulSoup(res.text, "lxml")

            if res.status_code in [403, 429, 503]:
                time.sleep(delay * (attempt + 1))

        except Exception as e:
            print("Lỗi kết nối:", e)
            time.sleep(delay)

    return None


# ============================================================
# NHẬN DIỆN SỐ CHƯƠNG
# ============================================================

def extract_chapter_number(name, url=""):

    name = html.unescape(str(name or "")).strip()
    url = unquote(str(url or ""))

    url_patterns = [
        r"/chuong-(\d+)(?:[-/]|$)",
        r"/chapter-(\d+)(?:[-/]|$)",
        r"/chuong/(\d+)(?:[-/]|$)",
        r"/chapter/(\d+)(?:[-/]|$)",
        r"(?:chuong|chapter)[-_ ]+(\d+)"
    ]

    for pattern in url_patterns:
        match = re.search(pattern, url, re.I)

        if match:
            return int(match.group(1))

    name_patterns = [
        r"^(?:chương|chuong|chapter|chap|hồi|hoi|quyển|quyen)\s*[-:#.]?\s*(\d+)",
        r"^c\s*(\d+)",
        r"^(\d+)\s*[-:.]",
        r"^(\d+)$"
    ]

    for pattern in name_patterns:
        match = re.search(pattern, name, re.I)

        if match:
            return int(match.group(1))

    return None


# ============================================================
# LẤY TÊN TRUYỆN, ẢNH BÌA VÀ DANH SÁCH CHƯƠNG
# ============================================================

def get_chapters(url):

    soup = get_content(url)

    if not soup:
        return [], "Truyện", None, []

    # Tên truyện
    og_title = soup.find("meta", property="og:title")

    if og_title and og_title.get("content"):
        title = og_title["content"]
    else:
        title_el = soup.select_one("h1") or soup.title
        title = title_el.get_text(strip=True) if title_el else "Truyện"

    if "|" in title:
        title = title.split("|")[0].strip()

    # Ảnh bìa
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
            ".entry-content img, .post-content img, article img,"
            ".wp-block-image img, .book img, .info-image img,"
            ".story-image img, img.cover, .detail img"
        )

        if img_el:
            cover_url = (
                img_el.get("data-src")
                or img_el.get("data-original")
                or img_el.get("src")
            )

    if cover_url:
        cover_url = urljoin(url, cover_url)

    # Danh sách chương
    chapter_map = {}
    base_host = urlparse(url).netloc.lower()

    def add_chapter(raw_url, name=""):

        if not raw_url:
            return

        raw_url = html.unescape(str(raw_url))
        raw_url = raw_url.replace("\\/", "/").strip()

        chapter_url = urldefrag(urljoin(url, raw_url))[0]
        parsed = urlparse(chapter_url)

        if parsed.netloc.lower() != base_host:
            return

        if any(x in parsed.path.lower() for x in [
            "wp-login",
            "author",
            "category",
            "tag",
            "feed"
        ]):
            return

        if "/chuong/" not in parsed.path.lower():
            return

        name = html.unescape(str(name or "")).strip()

        if not name:
            name = parsed.path.rstrip("/").split("/")[-1]

        number = extract_chapter_number(name, chapter_url)

        if number is None or number < 0:
            return

        if number not in chapter_map:
            chapter_map[number] = {
                "name": name,
                "url": chapter_url,
                "number": number
            }

    # Cách 1: Quét thẻ a
    for a in soup.find_all("a", href=True):

        name = (
            a.get_text(" ", strip=True)
            or a.get("title")
            or a.get("aria-label")
            or ""
        )

        add_chapter(a.get("href"), name)

    # Cách 2: Quét thuộc tính dữ liệu
    for tag in soup.find_all(True):

        for attr in [
            "data-href",
            "data-url",
            "data-link"
        ]:

            value = tag.get(attr)

            if value:
                name = (
                    tag.get("title")
                    or tag.get("aria-label")
                    or tag.get_text(" ", strip=True)
                )

                add_chapter(value, name)

    # Cách 3: Quét HTML thô
    raw_html = html.unescape(str(soup))
    raw_html = raw_html.replace("\\/", "/")

    raw_links = re.findall(
        r"""(?:https?://[^"'<>\\\s]+)?/chuong/[^"'<>\\\s]+""",
        raw_html,
        flags=re.I
    )

    for link in raw_links:
        add_chapter(link)

    # Sắp xếp
    chapters = sorted(
        chapter_map.values(),
        key=lambda x: x["number"]
    )

    # Kiểm tra chương thiếu
    missing = []

    if chapters:

        max_number = max(c["number"] for c in chapters)
        found = set(chapter_map.keys())

        missing = [
            n for n in range(1, max_number + 1)
            if n not in found
        ]

    print("=" * 45)
    print("TRUYỆN:", title)
    print("TỔNG CHƯƠNG:", len(chapters))
    print("CHƯƠNG THIẾU:", missing)
    print("=" * 45)

    return chapters, title, cover_url, missing


# ============================================================
# TẢI NỘI DUNG CHƯƠNG
# ============================================================

def download_chap(url):

    soup = get_content(url)

    if not soup:
        return None

    container = (
        soup.select_one(".entry-content")
        or soup.select_one(".reading-content")
        or soup.select_one(".text-left")
        or soup.select_one(".box-chap")
        or soup.select_one(".elementor-widget-theme-post-content")
        or soup.select_one(".post-content")
        or soup.select_one(".chapter-content")
        or soup.select_one("#chapter-c")
        or soup.select_one("article")
        or soup.select_one(".post-body")
        or soup.body
    )

    if not container:
        return None

    for garbage in container.select(
        ".entry-header, .post-info, .breadcrumbs, .breadcrumb,"
        "nav, footer, header, script, style, form, aside"
    ):
        garbage.decompose()

    paragraphs = container.find_all("p")
    valid_p = []

    ignore_keywords = [
        "bỏ qua nội dung",
        "trang chủ",
        "lượt xem:",
        "cập nhật:",
        "chia sẻ",
        "thích",
        "đang tải",
        "có liên quan",
        "báo lỗi",
        "khám phá thêm",
        "đăng nhập",
        "bình luận",
        "viết:",
        "danh sách"
    ]

    for p in paragraphs:

        text = p.get_text().strip()

        if not text:
            continue

        lower_text = text.lower()

        if any(kw in lower_text for kw in ignore_keywords) and len(text) < 80:
            continue

        valid_p.append(str(p))

    if valid_p:
        return "".join(valid_p)

    return str(container)


# ============================================================
# TẠO EPUB
# ============================================================

def create_epub(title, chapters, results, cover_url):

    book = epub.EpubBook()

    book.set_identifier(
        "truyen_" + re.sub(r"\W+", "", title)
    )

    book.set_title(title)
    book.set_language("vi")

    # Ảnh bìa
    if cover_url:

        try:
            img_res = scraper.get(cover_url, timeout=15)

            if img_res.status_code == 200:
                book.set_cover("cover.jpg", img_res.content)

        except Exception as e:
            print("Lỗi ảnh bìa:", e)

    chapters_list = []

    for i, c in enumerate(chapters):

        content = results.get(c["number"])

        if not content:
            continue

        chap = epub.EpubHtml(
            title=c["name"],
            file_name=f"chap_{c['number']}.xhtml",
            lang="vi"
        )

        chap.content = (
            f"<h2>{html.escape(c['name'])}</h2>{content}"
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

    file_out = f"{safe_title}.epub"

    epub.write_epub(file_out, book)

    return file_out, len(chapters_list)


# ============================================================
# TELEGRAM BOT
# ============================================================

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not update.message or not update.message.text:
        return

    url_match = re.findall(
        r"https?://[^\s]+",
        update.message.text
    )

    if not url_match:
        return

    story_url = url_match[0].rstrip(".,)")

    status = await update.message.reply_text(
        "⏳ Đang kết nối và quét danh sách chương..."
    )

    # Lấy danh sách chương
    chapters, title, cover_url, missing = await asyncio.to_thread(
        get_chapters,
        story_url
    )

    if not chapters:

        await status.edit_text(
            "❌ Không tìm thấy chương nào. "
            "Hãy kiểm tra lại đường dẫn truyện."
        )

        return

    missing_text = ""

    if missing:
        missing_text = (
            "\n⚠️ Chương chưa tìm thấy: "
            + ", ".join(map(str, missing[:30]))
        )

    await status.edit_text(
        f"📚 {title}\n"
        f"🔎 Tìm thấy {len(chapters)} chương."
        f"{missing_text}\n"
        f"⏳ Bắt đầu tải nội dung..."
    )

    # Tải nội dung
    results = {}
    failed = []

    for i, c in enumerate(chapters):

        number = c["number"]

        content = await asyncio.to_thread(
            download_chap,
            c["url"]
        )

        if content:
            results[number] = content
        else:
            failed.append(number)

        if i % 5 == 0 or i == len(chapters) - 1:

            pct = int(
                ((i + 1) / len(chapters)) * 100
            )

            try:
                await status.edit_text(
                    f"📚 {title}\n"
                    f"⏳ Đang tải: {pct}%\n"
                    f"({i + 1}/{len(chapters)})\n"
                    f"✅ Tải được: {len(results)}\n"
                    f"❌ Lỗi: {len(failed)}"
                )

            except Exception:
                pass

        await asyncio.sleep(REQUEST_DELAY)

    if not results:

        await status.edit_text(
            "❌ Không tải được nội dung chương nào."
        )

        return

    # Tạo EPUB
    file_out, total = await asyncio.to_thread(
        create_epub,
        title,
        chapters,
        results,
        cover_url
    )

    if not file_out:

        await status.edit_text(
            "❌ Không thể tạo EPUB."
        )

        return

    # Gửi file
    await status.edit_text(
        "⬆️ Đang gửi file EPUB..."
    )

    try:

        with open(file_out, "rb") as f:

            await update.message.reply_document(
                document=f,
                caption=(
                    f"✅ Hoàn tất: {title}\n"
                    f"📖 Đã tải: {total}/{len(chapters)} chương\n"
                    f"⚠️ Chương chưa tìm thấy: {len(missing)}\n"
                    f"❌ Chương lỗi tải nội dung: {len(failed)}"
                )
            )

    finally:

        if os.path.exists(file_out):
            os.remove(file_out)

    await status.delete()


# ============================================================
# MAIN
# ============================================================

def main():

    threading.Thread(
        target=run_web_server,
        daemon=True
    ).start()

    if not BOT_TOKEN:

        print("❌ Lỗi: Thiếu BOT_TOKEN!")
        return

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_message
        )
    )

    print("Bot Truyen đang chạy...")

    app.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
