"""
Module to import GitHub README documents into Atlassian Confluence
Fully updated version with:
- robust fenced code block parsing
- admonition → Confluence info panels
- ordered list normalization
- folder-ID handling
- image macro fixes
- cleaned directory walker
"""

# mypy: disable-error-code="import-untyped,attr-defined,no-untyped-call"

import os
import re
import uuid
import mimetypes
import argparse
from typing import Any, Optional
import markdown2
from atlassian import Confluence

# ---------------------------------------------------------
# ARGUMENT PARSER
# ---------------------------------------------------------

parser = argparse.ArgumentParser(description="Sync Markdown to Confluence")
parser.add_argument(
    "--root-page-id", required=True, help="Root Confluence page ID"
)
parser.add_argument(
    "--root-dir", default=".", help="Filesystem root directory"
)
parser.add_argument("--space", default=".", help="Confluence Space to use")
parser.add_argument("--confluence-url", required=True)
parser.add_argument("--confluence-email", required=True)

args = parser.parse_args()

ROOT_PARENT_PAGE_ID = args.root_page_id
ROOT_DIR = args.root_dir

print("Using argument for --root-page-id:   " + ROOT_PARENT_PAGE_ID)
print("Using argument for --root-dir:   " + ROOT_DIR)
# ---------------------------------------------------------
# CONNECT TO CONFLUENCE
# ---------------------------------------------------------

confluence = Confluence(
    url=args.confluence_url,
    username=args.confluence_email,
    password=os.environ["CONFLUENCE_API_TOKEN"],
)

SPACE = args.space

# ---------------------------------------------------------
# CHECK ROOT PAGE TYPE (FOLDER → CREATE REAL PAGE)
# ---------------------------------------------------------

root_obj = confluence.get_page_by_id(ROOT_PARENT_PAGE_ID, expand="type")

if not isinstance(root_obj, dict) or "id" not in root_obj:
    print(f"❌ Error: Cannot access root page ID {ROOT_PARENT_PAGE_ID}")
    print(f"Response: {root_obj}")
    raise KeyError(f"Root page not found or API error: {root_obj}")

if root_obj.get("type") == "folder":
    print("📁 Provided ID is a folder — creating real root page inside it…")
    new_page = confluence.create_page(
        space=SPACE,
        title="Documentation Root",
        parent_id=ROOT_PARENT_PAGE_ID,
        body="<p>Initializing…</p>",
    )
    if not isinstance(new_page, dict) or "id" not in new_page:
        print(f"❌ Error creating root page")
        print(f"Response: {new_page}")
        raise KeyError(f"API response missing 'id' field: {new_page}")
    ROOT_PARENT_PAGE_ID = new_page["id"]
    ROOT_PAGE_TITLE = "Documentation Root"
else:
    ROOT_PAGE_TITLE = root_obj.get("title", "Root")

IGNORED_DIRS = {
    "__pycache__",
    ".venv",
    "venv",
    ".terraform",
    ".git",
    "generated",
    ".idea",
    ".vscode",
    "node_modules",
    "architecture_diagrams/code",
    "architecture_diagrams/icons",
    "architecture_diagrams/images",
    "techlens",
    "tests/rsconnect",
    "pyterra/",
}

# ============================================================================
# UTILITIES
# ============================================================================


def get_or_create_page(title: str, parent_id: Optional[str]) -> Any:
    """
    Used to lookup a Confluence page, or create it if it does not exist already

    :param title: Title of the page
    :type title: str
    :param parent_id: Title of parent page
    :type parent_id: Optional[str]
    :return: ID of the created page
    :rtype: Any
    """
    page = confluence.get_page_by_title(SPACE, title)
    if page and isinstance(page, dict) and "id" in page:
        return page["id"]

    new_page_to_create = confluence.create_page(
        space=SPACE,
        title=title,
        parent_id=parent_id,
        body="<p>Initializing…</p>",
    )

    if not isinstance(new_page_to_create, dict) or "id" not in new_page_to_create:
        print(f"❌ Error creating page '{title}'")
        print(f"Response: {new_page_to_create}")
        raise KeyError(f"API response missing 'id' field for page '{title}': {new_page_to_create}")

    print(f"📘 Created page: {title}")
    return new_page_to_create["id"]


# ============================================================================
# IMAGE UPLOAD
# ============================================================================


def upload_image_as_attachment(page_id: str, image_path: str) -> str:
    """
    Uploads an image as an attachment for a page

    :param page_id: ID for the page
    :type page_id: str
    :param image_path: Path of the image to upload
    :type image_path: str
    :return: Filename of the uploaded attachment
    :rtype: str
    """
    filename = os.path.basename(image_path)
    mime = mimetypes.guess_type(image_path)[0] or "application/octet-stream"

    existing = confluence.get_attachments_from_content(page_id)
    names = [a["title"] for a in existing.get("results", [])]

    if filename in names:
        confluence.delete_attachment(page_id=page_id, filename=filename)

    print(f"📎 Uploading {filename} → page {page_id}")

    confluence.attach_file(
        filename=image_path,
        name=filename,
        content_type=mime,
        page_id=page_id,
        space=SPACE,
        comment="Uploaded via automation",
    )

    return filename


# ============================================================================
# ADMONITION PANEL HANDLING
# ============================================================================

admonitions: dict[str, str] = {}


def convert_admonitions(md: str) -> str:
    """
    Convert the blocks of GitHub markdown of "notes" to Confluence "info" blocks

    :param md: GitHub markdown to extract from
    :type md: str
    :return: Extracted block
    :rtype: str
    """
    macro_map = {
        "IMPORTANT": "warning",
        "WARNING": "warning",
        "CAUTION": "warning",
        "DANGER": "warning",
        "NOTE": "note",
        "INFO": "info",
        "TIP": "tip",
    }

    # Pattern A — [IMPORTANT]
    # Pattern A — [IMPORTANT]
    pattern1 = re.compile(
        r"""
        ^\[(IMPORTANT|WARNING|CAUTION|DANGER|NOTE|INFO|TIP)\]   # [IMPORTANT]
        \s*\n                                                   # newline
        (                                                       # start body
            (?:
                [ ]{0,4}.*\S.*\n                                # normal text
            )+
        )                                                       # end body
        (?=\n|$)                                                # stop at blank line or EOF
        """,
        re.VERBOSE | re.MULTILINE,
    )

    def repl1(m):
        label = m.group(1)
        body = m.group(2).strip()
        macro = macro_map[label]
        marker = f"<!--ADMON_{uuid.uuid4().hex}-->"
        admonitions[marker] = (
            f'<ac:structured-macro ac:name="{macro}">'
            f'<ac:parameter ac:name="title">{label}</ac:parameter>'
            f"<ac:rich-text-body>{body}</ac:rich-text-body>"
            f"</ac:structured-macro>"
        )
        return marker

    md = pattern1.sub(repl1, md)
    return md


# ============================================================================
# ROBUST FENCED CODE BLOCK EXTRACTION
# ============================================================================


def extract_fenced_blocks(
    md: str,
) -> tuple[str, dict[str, tuple[str, str]]]:
    """
    Extracts "fenced" blocks in GitHub markdown

    :param md: GitHub markdown to extract from
    :type md: str
    :return: Extracted block
    :rtype:tuple[str, dict[str, tuple[str, str]]]
    """
    blocks: dict[str, tuple[str, str]] = {}

    fenced = re.compile(
        r"(^|\n)([ \t]*)(`{3,})\s*([\w+-]*)\s*\n(.*?)\n\2\3[ \t]*",
        re.DOTALL | re.VERBOSE,
    )

    def repl(m):
        lang = m.group(4) or "none"
        code = m.group(5)
        marker = f"<!--CODEBLOCK_{uuid.uuid4().hex}-->"
        blocks[marker] = (lang, code)
        return "\n" + marker + "\n"

    md = fenced.sub(repl, md)
    return md, blocks


# ============================================================================
# REWRITE ANCHORS
# ============================================================================


def github_anchor_to_confluence(anchor: str) -> str:
    """
    Convert GitHub-style anchor (#my-header) → Confluence-style (#My-Header)
    """
    anchor = anchor.lstrip("#")

    # Split on hyphens and capitalize words
    words = anchor.split("-")

    # Capitalize each word
    words = [w.capitalize() for w in words if w]

    return "#" + "-".join(words)


# ============================================================================
# RESTORE CODE BLOCKS INTO CONFLUENCE
# ============================================================================


def restore_code_blocks(
    html: str, blocks: dict[str, tuple[Any | str, Any]]
) -> str:
    """
    Structure the extracted "fenced" blocks into Confluence markdown

    :param html: Body of code to structure within
    :type html: str
    :param blocks: Extracted code blocks
    :type blocks: dict[str, tuple[Any | str, Any]]
    :return: Body of markdown
    :rtype: str
    """
    for marker, (lang, code) in blocks.items():
        macro = (
            f'<ac:structured-macro ac:name="code">'
            f'<ac:parameter ac:name="language">{lang}</ac:parameter>'
            f"<ac:plain-text-body><![CDATA[{code}]]></ac:plain-text-body>"
            f"</ac:structured-macro>"
        )
        html = html.replace(marker, macro)
    return html


# ============================================================================
# MARKDOWN → HTML PIPELINE
# ============================================================================


def convert_markdown_with_images(md_path: str, page_id: str) -> str:
    """
    Converts GitHub image markdown into Confluence markdown

    :param md_path: Path to the markdown file to use
    :type md_path: str
    :param page_id: Page ID to insert the image attachment into
    :type page_id: str
    :return: Body of markdown
    :rtype: str
    """
    with open(md_path, "r", encoding="utf-8") as f:
        md = f.read()

    # Normalize GitHub 0. lists
    md = re.sub(r"(?m)^\s*0\.\s+", "1. ", md)

    # Convert admonitions first
    md = convert_admonitions(md)

    # Extract fenced code blocks
    md, blocks = extract_fenced_blocks(md)

    # IMAGE HANDLING
    def normalize_path(p: str) -> str:
        p = p.split("?")[0]
        p = os.path.normpath(p)
        direct = os.path.join(os.path.dirname(md_path), p)
        if os.path.exists(direct):
            return direct
        return os.path.join(ROOT_DIR, p.lstrip("./"))

    def img_repl(match):
        alt = match.group(1)
        rel_path = match.group(2)
        img_path = normalize_path(rel_path)

        if not os.path.exists(img_path):
            print(f"⚠️ Missing image: {rel_path}")
            return match.group(0)

        filename = upload_image_as_attachment(page_id, img_path)
        filename_safe = filename.replace("_", "\\_")

        return (
            f'<ac:image ac:alt="{alt}" ac:width="1200">'
            f'<ri:attachment ri:filename="{filename_safe}" />'
            f"</ac:image>"
        )

    image_pattern = re.compile(r"!\[(.*?)\]\((.*?)\)")
    md = image_pattern.sub(img_repl, md)

    def fix_internal_links(md: str) -> str:
        """
        Convert GitHub-style in-page links to Confluence anchors
        """

        pattern = re.compile(r"\[([^\]]+)\]\(#([^)]+)\)")

        def repl(match):
            text = match.group(1)
            anchor = match.group(2)

            new_anchor = github_anchor_to_confluence(anchor)

            return f"[{text}]({new_anchor})"

        return pattern.sub(repl, md)

    md = fix_internal_links(md)

    # Markdown → HTML
    html = markdown2.markdown(
        md,
        extras=["tables", "fenced-code-blocks", "code-friendly"],
    )

    # Restore code blocks
    html = restore_code_blocks(html, blocks)

    # Restore admonitions
    for marker, macro_html in admonitions.items():
        html = html.replace(marker, macro_html)

    return html


# ============================================================================
# DIRECTORY WALKER
# ============================================================================


def process_directory(path: str, parent_page_id: str | None):
    """
    Loop to process through directories looking for GitHub markdown files

    :param path: Path to scan through
    :type path: str
    :param parent_page_id: Parent page ID to use, and create pages beneath
    :type parent_page_id: str | None
    """
    folder_name = os.path.basename(path.rstrip("/"))

    if path == ROOT_DIR:
        page_id = parent_page_id
        page_title = ROOT_PAGE_TITLE
    else:
        page_id = get_or_create_page(folder_name, parent_page_id)
        page_title = folder_name

    # Process markdown files
    for f in sorted(os.listdir(path)):
        if not f.lower().endswith(".md"):
            continue

        md_path = os.path.join(path, f)

        # README.md populates the folder page
        if f.lower() == "readme.md":
            target_page_id = page_id
            title = page_title
        else:
            title = os.path.splitext(f)[0]
            target_page_id = get_or_create_page(title, page_id)

        print(f"\n📄 Updating page content → {title}")
        html = convert_markdown_with_images(md_path, target_page_id)

        confluence.update_page(
            page_id=target_page_id,
            title=title,
            body=html,
            representation="storage",
        )

        print(f"✅ Updated: {title}")

    # Recurse into subdirectories
    for dirname in sorted(os.listdir(path)):
        if dirname in IGNORED_DIRS:
            continue

        sub = os.path.join(path, dirname)

        if os.path.isdir(sub) and not dirname.startswith("."):
            process_directory(sub, page_id)


# ============================================================================
# MAIN
# ============================================================================

if __name__ == "__main__":
    print("🚀 Starting Confluence documentation sync…")
    process_directory(ROOT_DIR, ROOT_PARENT_PAGE_ID)
    print("\n✅ Finished")
