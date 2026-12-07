
import asyncio
import os
import re
import html
import threading
import time

from io import BytesIO
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import (
    urldefrag,
    urljoin,
    urlparse,
    unquote
)

import cloudscraper
from bs4 import BeautifulSoup
from ebooklib import epub
from PIL import Image, ImageOps

from telegram import Update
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
        self.send_header(
            "Content-type",
            "text/html; charset=utf-8"
        )
        self.end_headers()

        self.wfile.write(
            "Bot Truyen đang hoạt động!".encode("utf-8")
        )

    def do_HEAD(self):
        self.send_response(200)
        self.send_header(
            "Content-type",
            "text/html; charset=utf-8"
        )
        self.end_headers()

    def log_message(self, format, *args):
        return


def run_web_server():
    port = int(os.environ.get("PORT", 10000))

    server = HTTPServer(
        ("0.0.0.0", port),
        SimpleHTTPRequestHandler
    )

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
            res = scraper.get(
                url,
                timeout=30
            )

            if res.status_code == 200:
                return BeautifulSoup(
                    res.text,
                    "lxml"
                )

            print(
                f"[HTTP] {res.status_code}: {url}"
            )

            if res.status_code in [403, 429, 503]:
                time.sleep(
                    delay * (attempt + 1)
                )

        except Exception as e:

            print(
                f"Lỗi kết nối lần {attempt + 1}: {e}"
            )

            time.sleep(delay)

    return None


# ============================================================
# 4. XÁC ĐỊNH SỐ CHƯƠNG
# ============================================================

def extract_chapter_number(name, url=""):

    name = html.unescape(
        str(name or "")
    ).strip()

    path = unquote(
        urlparse(url).path
    )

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

    is_extra = any(x in lower for x in [
        "ngoai-truyen",
        "ngoại-truyện",
        "extra",
        "ngoai truyen"
    ])

    match = re.search(
        r"(?:chuong|chương|chapter)[\s_\-/]*(\d+)",
        text,
        re.IGNORECASE
    )

    if match:
        number = int(match.group(1))

    else:
        match = re.search(
            r"\b(\d+)\b",
            name
        )

        if not match:
            return 999999

        number = int(match.group(1))

    if is_extra:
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

    # Tên truyện
    og_title = soup.find(
        "meta",
        property="og:title"
    )

    if og_title and og_title.get("content"):
        title = og_title["content"].strip()

    else:
        title_el = (
            soup.select_one("h1")
            or soup.title
        )

        title = (
            title_el.get_text(" ", strip=True)
            if title_el
            else "Truyện"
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
        cover_url = urljoin(
            url,
            cover_url
        )

    # Danh sách chương
    found = {}

    base_host = (
        urlparse(url).hostname or ""
    ).lower().removeprefix("www.")

    def add_chapter(raw_url, chapter_name=""):

        if not raw_url:
            return

        raw_url = html.unescape(
            str(raw_url)
        ).replace("\\/", "/").strip()

        raw_url = raw_url.strip("\"' <>")

        if not raw_url:
            return

        full_url = urldefrag(
            urljoin(url, raw_url)
        )[0]

        parsed = urlparse(full_url)

        host = (
            parsed.hostname or ""
        ).lower().removeprefix("www.")

        path = unquote(parsed.path)

        if host != base_host:
            return

        if (
            "/chuong/" not in path.lower()
            and not re.search(
                r"/chuong[-_/]\d+",
                path,
                re.IGNORECASE
            )
        ):
            return

        number = extract_chapter_number(
            chapter_name,
            full_url
        )

        if number == 999999:
            return

        if not chapter_name:

            chapter_name = (
                path.rstrip("/").split("/")[-1]
            )

            chapter_name = unquote(
                chapter_name
            )

            chapter_name = re.sub(
                r"[-_]+",
                " ",
                chapter_name
            )

        found[full_url] = {
            "name": chapter_name,
            "url": full_url,
            "number": number
        }

    # Quét thẻ a và các thuộc tính chứa link
    for tag in soup.find_all(True):

        name = tag.get_text(
            " ",
            strip=True
        )

        for attr in [
            "href",
            "data-href",
            "data-url",
            "data-link"
        ]:

            value = tag.get(attr)

            if value:
                add_chapter(
                    value,
                    name
                )

    # Quét HTML thô, bao gồm nội dung ẩn
    raw_html = html.unescape(
        str(soup)
    ).replace("\\/", "/")

    patterns = [
        r"""(?:https?://[^"'<>\\\s]+)?/chuong/[^"'<>\\\s]+""",
        r"""(?:https?://[^"'<>\\\s]+)?/chuong-\d+[^"'<>\\\s]*"""
    ]

    for pattern in patterns:

        links = re.findall(
            pattern,
            raw_html,
            re.IGNORECASE
        )

        for link in links:

            link = link.rstrip(
                "),.;]}"
            )

            add_chapter(link)

    chapters = list(
        found.values()
    )

    chapters.sort(
        key=lambda x: (
            x["number"],
            x["url"]
        )
    )

    # Kiểm tra chương thiếu
    main_numbers = sorted(
        set(
            c["number"]
            for c in chapters
            if 1 <= c["number"] < 100000
        )
    )

    if main_numbers:

        expected = set(
            range(
                1,
                max(main_numbers) + 1
            )
        )

        missing = sorted(
            expected - set(main_numbers)
        )

        print("================================")
        print("TRUYỆN:", title)
        print("TỔNG LINK CHƯƠNG:", len(chapters))
        print("SỐ CHƯƠNG CHÍNH:", len(main_numbers))
        print("CHƯƠNG ĐẦU:", main_numbers[0])
        print("CHƯƠNG CUỐI:", main_numbers[-1])
        print("CHƯƠNG THIẾU:", missing)
        print("================================")

    for c in chapters:

        print(
            c["number"],
            c["name"],
            c["url"]
        )

    return chapters, title, cover_url


# ============================================================
# 6. LẤY TÊN CHƯƠNG CÓ DẤU TỪ TRANG ĐỌC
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
        "h2"
    ]

    for selector in selectors:

        element = soup.select_one(selector)

        if not element:
            continue

        name = element.get_text(
            " ",
            strip=True
        )

        if (
            name
            and len(name) < 200
            and not re.search(
                r"đăng nhập|bình luận|trang chủ",
                name,
                re.I
            )
        ):

            return html.unescape(
                name
            ).strip()

    # Open Graph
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

    # Title HTML
    if soup.title:

        name = soup.title.get_text(
            " ",
            strip=True
        )

        if name:
            return html.unescape(
                name
            ).strip()

    return fallback or "Chương chưa rõ tên"


# ============================================================
# 7. TẢI NỘI DUNG TỪNG CHƯƠNG
# ============================================================

def download_chap(url, fallback_name=""):

    soup = get_content(url)

    if not soup:

        print(
            "Không tải được chương:",
            url
        )

        return None, fallback_name

    # Lấy tên chương từ trang đọc
    chapter_title = get_chapter_title(
        soup,
        fallback_name
    )

    print(
        "[TÊN CHƯƠNG]",
        chapter_title
    )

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
    )

    if not container:
        container = soup

    # Loại bỏ thành phần không cần thiết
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
        "lúc",
        "danh sách"
    ]

    for p in paragraphs:

        text = p.get_text().strip()

        if not text:
            continue

        lower_text = text.lower()

        if (
            any(
                kw in lower_text
                for kw in ignore_keywords
            )
            and len(text) < 80
        ):
            continue

        valid_p.append(str(p))

    if valid_p:
        content = "".join(valid_p)
    else:
        content = str(container)

    return content, chapter_title


# ============================================================
# 8. CHUYỂN ẢNH BÌA THÀNH JPEG THỰC SỰ
# ============================================================

def get_cover_jpeg(cover_url):

    if not cover_url:
        return None

    try:

        response = scraper.get(
            cover_url,
            timeout=20
        )

        if response.status_code != 200:
            print(
                "Không tải được ảnh bìa:",
                response.status_code
            )
            return None

        # Đọc ảnh bằng Pillow, không phụ thuộc đuôi file
        image = Image.open(
            BytesIO(response.content)
        )

        image.seek(0)

        # Xoay ảnh theo EXIF nếu cần
        image = ImageOps.exif_transpose(image)

        # Chuyển sang RGB để lưu JPEG
        image = image.convert("RGB")

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=92,
            optimize=True
        )

        jpeg_data = output.getvalue()

        # Kiểm tra lại dữ liệu JPEG
        check_image = Image.open(
            BytesIO(jpeg_data)
        )

        if check_image.format != "JPEG":
            print("Ảnh bìa không phải JPEG hợp lệ.")
            return None

        check_image.verify()

        print(
            "Đã chuyển ảnh bìa thành JPEG:",
            len(jpeg_data),
            "bytes"
        )

        return jpeg_data

    except Exception as e:

        print(
            "Lỗi xử lý ảnh bìa:",
            e
        )

        return None


# ============================================================
# 9. CSS CĂN LỀ CHO KINDLE
# ============================================================

def create_book_css():

    css = """
    body {
        margin-left: 5%;
        margin-right: 5%;
        padding: 0;
        text-align: justify;
        line-height: 1.6;
        font-size: 1em;
    }

    p {
        margin-top: 0.5em;
        margin-bottom: 0.5em;
        text-indent: 1.5em;
        text-align: justify;
        line-height: 1.6;
    }

    h1, h2, h3 {
        text-align: center;
        font-weight: bold;
        margin-top: 1.2em;
        margin-bottom: 1em;
        line-height: 1.4;
    }

    img {
        max-width: 100%;
        height: auto;
    }
    """

    return epub.EpubItem(
        uid="book-style",
        file_name="style/book.css",
        media_type="text/css",
        content=css.encode("utf-8")
    )


# ============================================================
# 10. TẠO TRANG BÌA EPUB
# ============================================================

def create_cover_page(cover_item):

    cover_page = epub.EpubHtml(
        title="Bìa sách",
        file_name="cover.xhtml",
        lang="vi"
    )

    cover_page.content = """
    <?xml version="1.0" encoding="utf-8"?>
    <!DOCTYPE html>
    <html xmlns="http://www.w3.org/1999/xhtml"
          xmlns:epub="http://www.idpf.org/2007/ops"
          lang="vi"
          xml:lang="vi">

    <head>
        <title>Bìa sách</title>
        <meta charset="utf-8" />
        <style type="text/css">
            html, body {
                margin: 0;
                padding: 0;
                text-align: center;
            }

            img {
                display: block;
                max-width: 100%;
                max-height: 100%;
                width: auto;
                height: auto;
                margin: 0 auto;
            }
        </style>
    </head>

    <body>
        <div>
            <img src="images/cover.jpg"
                 alt="Bìa sách" />
        </div>
    </body>

    </html>
    """

    return cover_page


# ============================================================
# 11. TẠO FILE EPUB
# ============================================================

def create_epub_file(
    chapters,
    results,
    title,
    cover_url
):

    book = epub.EpubBook()

    book.set_identifier(
        "truyen_" + re.sub(
            r"\W+",
            "",
            title
        )
    )

    book.set_title(title)
    book.set_language("vi")

    # --------------------------------------------------------
    # ẢNH BÌA
    # --------------------------------------------------------

    cover_page = None

    cover_data = get_cover_jpeg(
        cover_url
    )

    if cover_data:

        try:

            cover_item = epub.EpubItem(
                uid="cover-image",
                file_name="images/cover.jpg",
                media_type="image/jpeg",
                content=cover_data
            )

            # Đánh dấu đây là ảnh bìa EPUB 3
            cover_item.properties = [
                "cover-image"
            ]

            book.add_item(cover_item)

            # Metadata ảnh bìa EPUB 2
            book.add_metadata(
                "OPF",
                "meta",
                "",
                {
                    "name": "cover",
                    "content": "cover-image"
                }
            )

            # Tạo trang bìa riêng
            cover_page = create_cover_page(
                cover_item
            )

            book.add_item(cover_page)

            print(
                "Đã thêm ảnh bìa và metadata vào EPUB."
            )

        except Exception as e:

            print(
                "Lỗi thiết lập ảnh bìa EPUB:",
                e
            )

            cover_page = None

    else:

        print(
            "Không có ảnh bìa hợp lệ, tiếp tục tạo EPUB không bìa."
        )

    # --------------------------------------------------------
    # CSS CĂN LỀ
    # --------------------------------------------------------

    book_css = create_book_css()

    book.add_item(book_css)

    # --------------------------------------------------------
    # TẠO CÁC CHƯƠNG
    # --------------------------------------------------------

    chapters_list = []

    for i, c in enumerate(chapters):

        content = results.get(i)

        if not content:
            continue

        chapter_title = c["name"]

        chap = epub.EpubHtml(
            title=chapter_title,
            file_name=f"chap_{i + 1}.xhtml",
            lang="vi"
        )

        chap.content = (
            f"<h2>{html.escape(chapter_title)}</h2>"
            f"{content}"
        )

        # Gắn CSS vào từng chương
        chap.add_item(book_css)

        book.add_item(chap)

        chapters_list.append(chap)

    if not chapters_list:
        return None, 0

    # --------------------------------------------------------
    # MỤC LỤC VÀ THỨ TỰ ĐỌC
    # --------------------------------------------------------

    book.toc = tuple(chapters_list)

    # Đưa trang bìa lên đầu spine
    if cover_page:

        book.spine = (
            [cover_page, "nav"] + chapters_list
        )

    else:

        book.spine = (
            ["nav"] + chapters_list
        )

    book.add_item(
        epub.EpubNcx()
    )

    book.add_item(
        epub.EpubNav()
    )

    # --------------------------------------------------------
    # LƯU FILE
    # --------------------------------------------------------

    safe_title = re.sub(
        r'[\\/*?:"<>|]',
        "",
        title
    ).strip() or "Truyen"

    file_out = safe_title + ".epub"

    epub.write_epub(
        file_out,
        book
    )

    print(
        "ĐÃ TẠO EPUB:",
        file_out
    )

    print(
        "SỐ CHƯƠNG:",
        len(chapters_list)
    )

    print(
        "CÓ TRANG BÌA:",
        bool(cover_page)
    )

    return file_out, len(chapters_list)


# ============================================================
# 12. XỬ LÝ TIN NHẮN TELEGRAM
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

    story_url = url_match[0].rstrip(
        ".,)"
    )

    # Quét danh sách chương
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

    # Tải nội dung từng chương
    for i, c in enumerate(chapters):

        content, actual_name = await asyncio.to_thread(
            download_chap,
            c["url"],
            c["name"]
        )

        results[i] = content

        # Cập nhật tên chương lấy từ trang đọc
        if actual_name:
            c["name"] = actual_name

        print(
            f"[CHƯƠNG {i + 1}] {c['name']}"
        )

        if (
            i % 5 == 0
            or i == len(chapters) - 1
        ):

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

    # Kiểm tra số chương tải thành công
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

    # Tạo EPUB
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

    await status.edit_text(
        "⬆️ Đang gửi file EPUB..."
    )

    try:

        with open(file_out, "rb") as f:

            await update.message.reply_document(
                document=f,
                caption=(
                    f"✅ Hoàn tất: {title}\n"
                    f"📖 Đã tải thành công {total}/"
                    f"{len(chapters)} chương.\n"
                    f"📚 Chương đã được sắp xếp tăng dần."
                )
            )

    finally:

        if os.path.exists(file_out):
            os.remove(file_out)

    await status.delete()


# ============================================================
# 13. KHỞI ĐỘNG BOT
# ============================================================

def main():

    if not BOT_TOKEN:

        print(
            "❌ Lỗi: Thiếu BOT_TOKEN!"
        )

        return

    threading.Thread(
        target=run_web_server,
        daemon=True
    ).start()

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

    print("BOT ĐANG KHỞI ĐỘNG...")

    app.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
