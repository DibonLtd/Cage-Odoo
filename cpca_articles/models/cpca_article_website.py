import base64
import mimetypes
import re

from odoo import api, models
from odoo.tools.mimetypes import guess_mimetype

# A whole <img> src value that is an Odoo image URL: root-relative ``/web/image/<id>...``
# or the same path on an absolute (or protocol-relative) URL. Anything else is left untouched.
WEB_IMAGE_RE = re.compile(
    r"(?:(?:https?:)?//[^/\"'\s?#]+)?/web/image/(\d+)(?:-[0-9a-f]+)?(?:/[^\"'?#\s]*)?(?:\?[^\"'#\s]*)?(?:#[^\"'\s]*)?",
    re.IGNORECASE,
)
IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
IMG_SRC_RE = re.compile(r"""(\bsrc\s*=\s*)(["'])(.*?)\2""", re.IGNORECASE | re.DOTALL)
RASTER_MIMETYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
FILE_KEY_RE = re.compile(r"(cover|download|img-([0-9]{1,18}))")


def web_image_id(src):
    """Attachment id when the whole src value is an Odoo /web/image/<id> URL, else None."""
    match = WEB_IMAGE_RE.fullmatch((src or "").strip())
    return int(match.group(1)) if match else None


def rewrite_body_images(body, kind, slug):
    """Rewrite only the ``src`` values of ``<img>`` tags that are /web/image/<id> URLs.

    The result is always the root-relative article file route; other src values are untouched.
    """
    prefix = f"/api/content/articles/{kind}/{slug}/files/img-"

    def fix_src(match):
        att_id = web_image_id(match.group(3))
        if att_id is None:
            return match.group(0)
        return f"{match.group(1)}{match.group(2)}{prefix}{att_id}{match.group(2)}"

    return IMG_TAG_RE.sub(lambda tag: IMG_SRC_RE.sub(fix_src, tag.group(0)), body or "")


def referenced_image_ids(body):
    """Attachment ids referenced by /web/image/<id> in the src of <img> tags of the body."""
    ids = set()
    for tag in IMG_TAG_RE.findall(body or ""):
        for src in IMG_SRC_RE.finditer(tag):
            att_id = web_image_id(src.group(3))
            if att_id is not None:
                ids.add(att_id)
    return ids


def parse_file_key(file_key):
    """Return ("cover"|"download", None), ("img", id) or None when the key is not valid."""
    if not isinstance(file_key, str):
        return None
    match = FILE_KEY_RE.fullmatch(file_key)
    if not match:
        return None
    if match.group(2) is not None:
        return ("img", int(match.group(2)))
    return (match.group(1), None)


class CpcaArticleCategoryWebsite(models.Model):
    _inherit = "cpca.article.category"

    @api.model
    def cpca_active_list(self):
        return [{"slug": c.slug, "name": c.name} for c in self.search([("active", "=", True)])]


class CpcaResourceTypeWebsite(models.Model):
    _inherit = "cpca.resource.type"

    @api.model
    def cpca_active_list(self):
        return [{"slug": t.slug, "name": t.name, "icon": t.icon or "file-text"} for t in self.search([("active", "=", True)])]


class CpcaArticleWebsite(models.Model):
    _inherit = "cpca.article"

    @api.model
    def _cpca_published_domain(self, kind=None, slug=None, featured=None):
        domain = [("state", "=", "published")]
        if kind is not None:
            domain.append(("kind", "=", kind))
        if slug is not None:
            domain.append(("slug", "=", slug))
        if featured is not None:
            domain.append(("featured", "=", bool(featured)))
        return domain

    def _cpca_summary_payloads(self):
        """Summary payloads for these (already verified published) articles."""
        attachments = (
            self.env["ir.attachment"]
            .sudo()
            .search(
                [
                    ("res_model", "=", "cpca.article"),
                    ("res_id", "in", self.ids),
                    ("res_field", "in", ["cover_image", "download_file"]),
                ]
            )
        )
        has_cover = {a.res_id for a in attachments if a.res_field == "cover_image"}
        has_download = {a.res_id for a in attachments if a.res_field == "download_file"}
        payloads = []
        for article in self:
            category = article.category_id.sudo()
            rtype = article.type_id.sudo()
            author = article.byline or article.author_id.sudo().name or ""
            download_name = None
            if article.kind == "resource" and article.id in has_download:
                download_name = article.download_filename or "download"
            payloads.append(
                {
                    "kind": article.kind,
                    "slug": article.slug,
                    "title": article.name,
                    "summary": article.summary or "",
                    "category": {"slug": category.slug, "name": category.name},
                    "type": {"slug": rtype.slug, "name": rtype.name, "icon": rtype.icon or "file-text"} if rtype else None,
                    "author": author,
                    "date": article.publish_date.isoformat() if article.publish_date else None,
                    "read_minutes": article.read_minutes,
                    "featured": bool(article.featured),
                    "has_cover": article.id in has_cover,
                    "download_name": download_name,
                }
            )
        return payloads

    @api.model
    def _cpca_get_published(self, kind, slug):
        if not isinstance(kind, str) or not isinstance(slug, str):
            return self.browse()
        return self.search(self._cpca_published_domain(kind=kind, slug=slug), limit=1)

    @api.model
    def cpca_published_list(self, kind=None, featured=None):
        if kind is not None and not isinstance(kind, str):
            return []
        articles = self.search(self._cpca_published_domain(kind=kind, featured=featured))
        return articles._cpca_summary_payloads()

    @api.model
    def cpca_published_get(self, kind, slug):
        article = self._cpca_get_published(kind, slug)
        if not article:
            return False
        payload = article._cpca_summary_payloads()[0]
        payload["body_html"] = rewrite_body_images(article.body, article.kind, article.slug)
        return payload

    @api.model
    def cpca_published_file(self, kind, slug, file_key):
        parsed = parse_file_key(file_key)
        if not parsed:
            return False
        article = self._cpca_get_published(kind, slug)
        if not article:
            return False
        article = article.sudo()
        what, att_id = parsed
        if what == "img":
            attachment = self.env["ir.attachment"].sudo().browse(att_id).exists()
            if (
                not attachment
                or attachment.res_model != "cpca.article"
                or attachment.res_id != article.id
                or attachment.res_field
                or att_id not in referenced_image_ids(article.body)
                or attachment.mimetype not in RASTER_MIMETYPES
            ):
                return False
            raw = bytes(attachment.raw or b"")
            filename = attachment.name or f"image-{attachment.id}"
            mimetype = attachment.mimetype
        elif what == "cover":
            if not article.cover_image:
                return False
            raw = bytes(article.cover_image)
            mimetype = guess_mimetype(raw, default="application/octet-stream")
            if mimetype not in RASTER_MIMETYPES:
                return False
            filename = f"{article.slug}-cover{mimetypes.guess_extension(mimetype) or ''}"
        else:  # download
            if article.kind != "resource" or not article.download_file:
                return False
            raw = bytes(article.download_file)
            filename = article.download_filename or f"{article.slug}-download"
            mimetype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        return {"filename": filename, "mimetype": mimetype, "data_b64": base64.b64encode(raw).decode()}
