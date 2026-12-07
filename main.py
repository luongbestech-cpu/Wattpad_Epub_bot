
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
# 5. TÌM URL ẢNH BÌA
# ============================================================

def find_cover_url(soup, page_url):

    meta_selectors = [
        ("property", "og:image"),
        ("property", "og:image:url"),
        ("name", "twitter:image"),
        ("name", "twitter:image:src"),
        ("itemprop", "image")
    ]

    for attr, value in meta_selectors:

        tag = soup.find(
            "meta",
            attrs={attr: value}
        )

        if tag and tag.get("content"):

            cover = tag["content"].strip()

            if cover:
                return urljoin(
                    page_url,
                    cover
                )

    selectors = [
        ".book-avatar img",
        ".book-cover img",
        ".book img",
        ".info-image img",
        ".story-image img",
        ".product-image img",
        ".detail img",
        ".entry-content img",
        ".post-content img",
        "article img",
        ".wp-block-image img",
        "img.cover"
    ]

    possible_attrs = [
        "data-src",
        "data-original",
        "data-lazy-src",
        "data-image",
        "data-url",
        "src"
    ]

    for selector in selectors:

        img = soup.select_one(selector)

        if not img:
            continue

        for attr in possible_attrs:

            value = img.get(attr)

            if value and value.strip():

                return urljoin(
                    page_url,
                    value.strip()
                )

        srcset = img.get("srcset")

        if srcset:

            first_image = (
                srcset.split(",")[0]
                .strip()
                .split(" ")[0]
            )

            if first_image:
                return urljoin(
                    page_url,
                    first_image
                )

    return None


# ============================================================
# 6. TẢI ẢNH VÀ CHUYỂN THÀNH JPEG
# ============================================================

def get_cover_jpeg(cover_url, referer=None):

    if not cover_url:
        print("[COVER] Không có URL ảnh bìa.")
        return None

    headers = {
        "User-Agent":
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36",

        "Accept":
            "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"
    }

    if referer:
        headers["Referer"] = referer

    for attempt in range(3):

        try:

            print(
                f"[COVER] Đang tải: {cover_url}"
            )

            response = scraper.get(
                cover_url,
                headers=headers,
                timeout=30
            )

            print(
                "[COVER] HTTP:",
                response.status_code
            )

            print(
                "[COVER] Content-Type:",
                response.headers.get("Content-Type")
            )

            if response.status_code != 200:
                time.sleep(1)
                continue

            if not response.content:
                print("[COVER] Ảnh rỗng.")
                continue

            image = Image.open(
                BytesIO(response.content)
            )

            print(
                "[COVER] Định dạng gốc:",
                image.format
            )

            print(
                "[COVER] Kích thước:",
                image.size
            )

            try:
                image.seek(0)
            except Exception:
                pass

            image = ImageOps.exif_transpose(
                image
            )

            if image.mode in ("RGBA", "LA"):

                rgba = image.convert("RGBA")

                background = Image.new(
                    "RGB",
                    rgba.size,
                    (255, 255, 255)
                )

                background.paste(
                    rgba,
                    mask=rgba.getchannel("A")
                )

                image = background

            else:
                image = image.convert("RGB")

            output = BytesIO()

            image.save(
                output,
                format="JPEG",
                quality=95,
                optimize=True
            )

            jpeg_data = output.getvalue()

            check_image = Image.open(
                BytesIO(jpeg_data)
            )

            check_image.verify()

            print(
                "[COVER] Đã chuyển JPEG thành công:",
                len(jpeg_data),
                "bytes"
            )

            return jpeg_data

        except Exception as e:

            print(
                f"[COVER ERROR] Lần {attempt + 1}: {e}"
            )

            time.sleep(1)

    print(
        "[COVER] Không thể tải hoặc chuyển ảnh."
    )

    return None


# ============================================================
# 7. LẤY DANH SÁCH CHƯƠNG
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
    cover_url = find_cover_url(
        soup,
        url
    )

    print("[TRUYỆN]", title)
    print("[URL BÌA]", cover_url)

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
# 8. LẤY TÊN CHƯƠNG CÓ DẤU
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

        name = soup.title.get_text(
            " ",
            strip=True
        )

        if name:
            return html.unescape(name).strip()

    return fallback or "Chương chưa rõ tên"


# ============================================================
# 9. TẢI NỘI DUNG TỪNG CHƯƠNG
# ============================================================

def download_chap(url, fallback_name=""):

    soup = get_content(url)

    if not soup:

        print(
            "Không tải được chương:",
            url
        )

        return None, fallback_name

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
# 10. TẠO TRANG BÌA EPUB
# ============================================================

def create_cover_page(book):

    cover_page = epub.EpubHtml(
        uid="cover-page",
        file_name="cover.xhtml",
        title="Bìa sách",
        lang="vi"
    )

    cover_page.content = """
    <html xmlns="http://www.w3.org/1999/xhtml">
    <head>
        <title>Bìa sách</title>
        <style>
            html, body {
                margin: 0;
                padding: 0;
                width: 100%;
                height: 100%;
                text-align: center;
                background: white;
            }

            body {
                display: flex;
                align-items: center;
                justify-content: center;
            }

            img {
                display: block;
                margin: auto;
                max-width: 100%;
                max-height: 100%;
                width: auto;
                height: auto;
                object-fit: contain;
            }
        </style>
    </head>
    <body>
        <img
            src="images/cover.jpg"
            alt="Bìa sách"
        />
    </body>
    </html>
    """

    book.add_item(cover_page)

    return cover_page


# ============================================================
# 11. TẠO FILE EPUB
# ============================================================

def create_epub_file(
    chapters,
    results,
    title,
    cover_url,
    referer_url
):

    print("\n================================")
    print("BẮT ĐẦU TẠO EPUB")
    print("================================")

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
    # CSS CĂN LỀ VÀ ĐỊNH DẠNG CHỮ CHO KINDLE
    # --------------------------------------------------------

    style = """
    body {
        margin-left: 5%;
        margin-right: 5%;
        text-align: justify;
        line-height: 1.5;
    }

    p {
        text-align: justify;
        text-indent: 1.5em;
        margin-top: 0;
        margin-bottom: 0.8em;
    }

    h2 {
        text-align: center;
        text-indent: 0;
        margin-top: 1em;
        margin-bottom: 1.5em;
    }
    """

    nav_css = epub.EpubItem(
        uid="style",
        file_name="style/book.css",
        media_type="text/css",
        content=style
    )

    book.add_item(nav_css)

    book.add_metadata(
        "DC",
        "creator",
        "Truyen Bot"
    )

    # --------------------------------------------------------
    # TẢI VÀ NHÚNG ẢNH BÌA JPEG
    # --------------------------------------------------------

    cover_page = None
    cover_item = None

    if cover_url:

        cover_data = get_cover_jpeg(
            cover_url,
            referer=referer_url
        )

        if cover_data:

            cover_item = epub.EpubItem(
                uid="cover-image",
                file_name="images/cover.jpg",
                media_type="image/jpeg",
                content=cover_data
            )

            cover_item.properties = [
                "cover-image"
            ]

            book.add_item(cover_item)

            book.add_metadata(
                "OPF",
                "meta",
                "",
                {
                    "name": "cover",
                    "content": "cover-image"
                }
            )

            cover_page = create_cover_page(book)

            print(
                "[EPUB] Đã nhúng ảnh bìa JPEG."
            )

        else:

            print(
                "[EPUB] Không tạo được ảnh bìa."
            )

    else:

        print(
            "[EPUB] Không tìm thấy URL ảnh bìa."
        )

    # --------------------------------------------------------
    # TẠO CÁC CHƯƠNG
    # --------------------------------------------------------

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

        # Gắn CSS căn lề vào từng chương
        chap.add_item(nav_css)

        chap.content = (
            f"<h2>{html.escape(c['name'])}</h2>"
            f"{content}"
        )

        book.add_item(chap)

        chapters_list.append(chap)

    if not chapters_list:
        return None, 0

    # --------------------------------------------------------
    # MỤC LỤC
    # --------------------------------------------------------

    book.toc = tuple(chapters_list)

    book.add_item(
        epub.EpubNcx()
    )

    book.add_item(
        epub.EpubNav()
    )

    # --------------------------------------------------------
    # THỨ TỰ ĐỌC
    # --------------------------------------------------------

    if cover_page:

        book.spine = (
            [cover_page, "nav"]
            + chapters_list
        )

    else:

        book.spine = (
            ["nav"]
            + chapters_list
        )

    # --------------------------------------------------------
    # GHI FILE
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
        "[EPUB] Tổng chương:",
        len(chapters_list)
    )

    print(
        "[EPUB] Có ảnh bìa:",
        "CÓ" if cover_item else "KHÔNG"
    )

    print(
        "[EPUB] Đã áp dụng CSS căn lề hai bên."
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

    # --------------------------------------------------------
    # QUÉT DANH SÁCH CHƯƠNG
    # --------------------------------------------------------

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

    # --------------------------------------------------------
    # TẢI NỘI DUNG TỪNG CHƯƠNG
    # --------------------------------------------------------

    for i, c in enumerate(chapters):

        content, actual_name = await asyncio.to_thread(
            download_chap,
            c["url"],
            c["name"]
        )

        results[i] = content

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

    # --------------------------------------------------------
    # KIỂM TRA SỐ CHƯƠNG TẢI THÀNH CÔNG
    # --------------------------------------------------------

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

    # --------------------------------------------------------
    # TẠO EPUB
    # --------------------------------------------------------

    await status.edit_text(
        "📖 Đang tạo EPUB và xử lý ảnh bìa..."
    )

    file_out, total = await asyncio.to_thread(
        create_epub_file,
        chapters,
        results,
        title,
        cover_url,
        story_url
    )

    if not file_out:

        await status.edit_text(
            "❌ Không thể tạo file EPUB."
        )

        return

    # --------------------------------------------------------
    # GỬI FILE
    # --------------------------------------------------------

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
                    f"🖼️ Ảnh bìa: "
                    f"{'Đã nhúng JPEG' if cover_url else 'Không tìm thấy'}\n"
                    f"📐 Đã căn lề hai bên cho Kindle.\n"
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
