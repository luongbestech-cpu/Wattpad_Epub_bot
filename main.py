import asyncio
import os
import re
import html
import threading
import time

from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urldefrag, urljoin, urlparse, unquote

import cloudscraper
from bs4 import BeautifulSoup
from ebooklib import epub

from telegram import Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters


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

BOT_TOKEN = os.getenv("BOT_TOKEN_TRUYEN") or os.getenv("BOT_TOKEN")

scraper = cloudscraper.create_scraper(
    browser={"browser": "chrome", "platform": "windows", "desktop": True}
)

EXTRA_MARKERS = (
    "ngoai-truyen", "ngoại-truyện", "ngoai truyen", "ngoại truyện",
    "phien-ngoai", "phiên-ngoại", "phien ngoai", "phiên ngoại",
    "ngoai-thien", "ngoại thiên", "extra", "fanwai", "番外"
)


# ============================================================
# 3. LẤY HTML WEBSITE
# ============================================================

def get_content(url, retries=3, delay=2):
    for attempt in range(retries):
        try:
            res = scraper.get(url, timeout=30)
            if res.status_code == 200:
                # Dùng encoding do requests xác định; fallback UTF-8 nếu thiếu.
                if not res.encoding:
                    res.encoding = "utf-8"
                return BeautifulSoup(res.text, "lxml")

            print(f"[HTTP] {res.status_code}: {url}")
            if res.status_code in [403, 429, 503]:
                time.sleep(delay * (attempt + 1))

        except Exception as e:
            print(f"Lỗi kết nối lần {attempt + 1}: {e}")
            time.sleep(delay)

    return None


# ============================================================
# 4. XÁC ĐỊNH SỐ CHƯƠNG
# ============================================================

def extract_chapter_number(name, url=""):
    name = html.unescape(str(name or "")).strip()
    path = unquote(urlparse(url).path)
    text = f"{path} {name}"
    lower = text.casefold()

    if any(x in lower for x in (
        "gioi-thieu", "giới thiệu", "van-an", "văn án", "van an", "person"
    )):
        return -1

    is_extra = any(marker in lower for marker in EXTRA_MARKERS)

    # Phiên ngoại 1 / Ngoại truyện 2 / Extra 3
    if is_extra:
        match = re.search(
            r"(?:phiên[\s_-]*ngoại|ngoại[\s_-]*truyện|ngoại[\s_-]*thiên|"
            r"extra|fanwai|番外)[\s_:#-]*(\d+)",
            text,
            re.IGNORECASE
        )
        if not match:
            match = re.search(r"\b(\d+)\b", name)
        number = int(match.group(1)) if match else 99999
        return 100000 + number

    match = re.search(
        r"(?:chuong|chương|chapter)[\s_\-/]*(\d+)",
        text,
        re.IGNORECASE
    )
    if match:
        return int(match.group(1))

    match = re.search(r"\b(\d+)\b", name)
    if match:
        return int(match.group(1))

    return 999999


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
        title = title_el.get_text(" ", strip=True) if title_el else "Truyện"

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
            ".entry-content img, .post-content img, article img, "
            ".wp-block-image img, .book img, .info-image img, "
            ".story-image img, .product-image img, img.cover, .detail img"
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
    base_host = (urlparse(url).hostname or "").lower().removeprefix("www.")

    def add_chapter(raw_url, chapter_name=""):
        if not raw_url:
            return

        raw_url = html.unescape(str(raw_url)).replace("\\/", "/").strip()
        raw_url = raw_url.strip("\"' <>")
        if not raw_url or raw_url.startswith(("javascript:", "mailto:", "#")):
            return

        full_url = urldefrag(urljoin(url, raw_url))[0]
        parsed = urlparse(full_url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        path = unquote(parsed.path)
        if host != base_host:
            return

        combined = f"{path} {chapter_name}".casefold()
        is_extra_link = any(marker in combined for marker in EXTRA_MARKERS)
        is_chapter_path = (
            "/chuong/" in path.casefold()
            or re.search(r"/chuong[-_/]\d+", path, re.IGNORECASE)
            or re.search(r"/(?:chapter|chap)[-_/]?\d+", path, re.IGNORECASE)
        )

        # Cho phép link Phiên ngoại dù URL không chứa /chuong/.
        if not (is_chapter_path or is_extra_link):
            return

        number = extract_chapter_number(chapter_name, full_url)
        if number in (-1, 999999):
            # Với link ngoại truyện, có thể số chỉ nằm trong slug URL.
            if is_extra_link:
                number = extract_chapter_number(path, full_url)
            if number in (-1, 999999):
                return

        if not chapter_name:
            chapter_name = unquote(path.rstrip("/").split("/")[-1])
            chapter_name = re.sub(r"[-_]+", " ", chapter_name)

        found[full_url] = {
            "name": chapter_name,
            "url": full_url,
            "number": number
        }

    # Quét các thẻ có link, giữ cả tên hiển thị của liên kết.
    for tag in soup.find_all(True):
        name = tag.get_text(" ", strip=True)
        for attr in ("href", "data-href", "data-url", "data-link"):
            value = tag.get(attr)
            if value:
                add_chapter(value, name)

    # Quét link chương/phiên ngoại trong HTML thô.
    raw_html = html.unescape(str(soup)).replace("\\/", "/")
    patterns = [
        r"""(?:https?://[^"'<>\\\s]+)?/chuong/[^"'<>\\\s]+""",
        r"""(?:https?://[^"'<>\\\s]+)?/chuong-\d+[^"'<>\\\s]*""",
        r"""(?:https?://[^"'<>\\\s]+)?/[^"'<>\\\s]*(?:phien-ngoai|ngoai-truyen|extra|fanwai)[^"'<>\\\s]*"""
    ]
    for pattern in patterns:
        for link in re.findall(pattern, raw_html, re.IGNORECASE):
            add_chapter(link.rstrip("),.;]}"))

    chapters = list(found.values())
    chapters.sort(key=lambda x: (x["number"], x["url"]))

    main_numbers = sorted(set(
        c["number"] for c in chapters if 1 <= c["number"] < 100000
    ))
    if main_numbers:
        expected = set(range(1, max(main_numbers) + 1))
        missing = sorted(expected - set(main_numbers))
        print("================================")
        print("TRUYỆN:", title)
        print("TỔNG LINK CHƯƠNG:", len(chapters))
        print("SỐ CHƯƠNG CHÍNH:", len(main_numbers))
        print("CHƯƠNG ĐẦU:", main_numbers[0])
        print("CHƯƠNG CUỐI:", main_numbers[-1])
        print("CHƯƠNG THIẾU:", missing)
        print("================================")

    for c in chapters:
        print(c["number"], c["name"], c["url"])

    return chapters, title, cover_url


# ============================================================
# 6. LẤY TÊN CHƯƠNG CÓ DẤU TỪ TRANG ĐỌC
# ============================================================

def get_chapter_title(soup, fallback=""):
    selectors = [
        "h1.entry-title", ".entry-title", ".chapter-title",
        ".chapter-name", ".post-title", "article h1", "article h2",
        "h1", "h2"
    ]
    for selector in selectors:
        element = soup.select_one(selector)
        if not element:
            continue
        name = element.get_text(" ", strip=True)
        if (
            name and len(name) < 200
            and not re.search(r"đăng nhập|bình luận|trang chủ", name, re.I)
        ):
            return html.unescape(name).strip()

    og_title = soup.find("meta", property="og:title")
    if og_title and og_title.get("content"):
        name = html.unescape(og_title["content"]).strip()
        if name:
            return name

    if soup.title:
        name = soup.title.get_text(" ", strip=True)
        if name:
            return html.unescape(name).strip()

    return fallback or "Chương chưa rõ tên"


# ============================================================
# 7. TẢI NỘI DUNG TỪNG CHƯƠNG
# ============================================================

def download_chap(url, fallback_name=""):
    soup = get_content(url)
    if not soup:
        print("Không tải được chương:", url)
        return None, fallback_name

    chapter_title = get_chapter_title(soup, fallback_name)
    print("[TÊN CHƯƠNG]", chapter_title)

    selectors = [
        ".entry-content", ".reading-content", ".text-left", ".box-chap",
        ".elementor-widget-theme-post-content", ".post-content",
        ".chapter-content", "#chapter-c", "article", ".post-body"
    ]
    container = None
    for selector in selectors:
        candidate = soup.select_one(selector)
        if candidate and candidate.get_text(" ", strip=True):
            container = candidate
            break
    if not container:
        container = soup.body or soup

    # Chỉ loại thành phần giao diện rõ ràng; KHÔNG lọc đoạn theo từ khóa.
    for garbage in container.select(
        "script, style, form, nav, footer, header, aside, "
        ".breadcrumbs, .breadcrumb, .post-info, .entry-header, "
        ".social-share, .share-buttons, .related-posts, "
        ".comments, #comments"
    ):
        garbage.decompose()

    # Giữ nguyên toàn bộ HTML trong vùng nội dung, bao gồm mọi câu có chữ
    # "không". Không dùng danh sách ignore_keywords vì có thể xóa nguyên đoạn.
    content = "".join(str(child) for child in container.contents).strip()
    if not content:
        content = str(container)

    visible_text = container.get_text(" ", strip=True)
    print(f"[NỘI DUNG] {len(visible_text)} ký tự: {url}")
    if len(visible_text) < 30:
        print("[CẢNH BÁO] Nội dung chương rất ngắn:", url)
        return None, chapter_title

    return content, chapter_title


# ============================================================
# 8. TẢI VÀ TẠO FILE EPUB
# ============================================================

def create_epub_file(chapters, results, title, cover_url):
    book = epub.EpubBook()
    book.set_identifier("truyen_" + re.sub(r"\W+", "", title))
    book.set_title(title)
    book.set_language("vi")

    if cover_url:
        try:
            img_res = scraper.get(cover_url, timeout=15)
            if img_res.status_code == 200:
                book.set_cover("cover.jpg", img_res.content)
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
            '<html xmlns="http://www.w3.org/1999/xhtml">'
            '<head><meta charset="utf-8" />'
            '<title>' + html.escape(c["name"]) + '</title></head><body>'
            f"<h2>{html.escape(c['name'])}</h2>"
            f"{content}</body></html>"
        )
        book.add_item(chap)
        chapters_list.append(chap)

    if not chapters_list:
        return None, 0

    book.toc = tuple(chapters_list)
    book.spine = ["nav"] + chapters_list
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())

    safe_title = re.sub(r'[\\/*?:"<>|]', "", title).strip() or "Truyen"
    file_out = safe_title + ".epub"
    epub.write_epub(file_out, book)
    return file_out, len(chapters_list)


# ============================================================
# 9. XỬ LÝ TIN NHẮN TELEGRAM
# ============================================================

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return

    message_text = update.message.text or ""
    url_match = re.findall(r"https?://[^\s]+", message_text)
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
            "❌ Không tìm thấy chương nào. Hãy kiểm tra lại đường dẫn truyện."
        )
        return

    await status.edit_text(
        f"📚 {title}\n✅ Tìm thấy {len(chapters)} chương.\n⏳ Đang tải nội dung..."
    )

    results = {}
    for i, c in enumerate(chapters):
        content, actual_name = await asyncio.to_thread(
            download_chap, c["url"], c["name"]
        )
        results[i] = content
        if actual_name:
            c["name"] = actual_name

        print(f"[CHƯƠNG {i + 1}] {c['name']}")
        if i % 5 == 0 or i == len(chapters) - 1:
            pct = int(((i + 1) / len(chapters)) * 100)
            try:
                await status.edit_text(
                    f"📚 {title}\n⏳ Đang tải: {pct}%\n({i + 1}/{len(chapters)})"
                )
            except Exception:
                pass
        await asyncio.sleep(1.2)

    success_count = sum(1 for value in results.values() if value)
    print("TẢI THÀNH CÔNG:", success_count, "/", len(chapters))
    if success_count == 0:
        await status.edit_text("❌ Không tải được nội dung chương nào.")
        return

    file_out, total = await asyncio.to_thread(
        create_epub_file, chapters, results, title, cover_url
    )
    if not file_out:
        await status.edit_text("❌ Không thể tạo file EPUB.")
        return

    await status.edit_text("⬆️ Đang gửi file EPUB...")
    try:
        with open(file_out, "rb") as f:
            await update.message.reply_document(
                document=f,
                caption=(
                    f"✅ Hoàn tất: {title}\n"
                    f"📖 Đã tải thành công {total}/{len(chapters)} chương.\n"
                    f"📚 Chương đã được sắp xếp tăng dần."
                )
            )
    finally:
        if os.path.exists(file_out):
            os.remove(file_out)

    await status.delete()


# ============================================================
# 10. KHỞI ĐỘNG BOT
# ============================================================

def main():
    if not BOT_TOKEN:
        print("❌ Lỗi: Thiếu BOT_TOKEN!")
        return

    threading.Thread(target=run_web_server, daemon=True).start()

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
    )

    print("BOT ĐANG KHỞI ĐỘNG...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
