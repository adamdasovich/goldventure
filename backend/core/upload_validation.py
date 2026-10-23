"""
Server-side validation for files users upload into MEDIA_ROOT.

Why this exists (2026-10-23 security review): nginx serves /media/ from the
site's own origin. The company-portal and property-media uploads accepted any
file name, so a company user or prospector could store an .html or .svg file
and have juniorminingintelligence.com serve it as a page, with the site's
cookies in scope. The upload modals filter by MIME type in the browser
(CompanyResourceUploadModal.tsx, ResourceUploadModal.tsx), but a browser check
binds nobody who speaks HTTP. This module is the server-side twin of those
maps, and the /media/ location in nginx refuses the active-content extensions
outright as a second layer.

Three things are checked, because the name and the Content-Type header are
both the client's to choose:

* the extension is one of the document and image types the product accepts;
* the extension is allowed for the resource/media type the row will carry
  (an "image" row cannot point at a .pdf, a "document" row at a .png);
* the first bytes are what that extension says they are.

The browser's Content-Type, when it sends one, must agree with the extension
too; an absent or generic (application/octet-stream) type is accepted, since
some clients send nothing for Office files.
"""
import os
from typing import Optional

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # what both upload modals enforce

# extension -> the Content-Type values a browser sends for it
# A browser without the Office types registered sends a zip type for OOXML,
# and a few send application/x-pdf; the magic-byte check below is what the
# decision rests on, the header only has to not contradict the extension.
_ZIP_TYPES = {'application/zip', 'application/x-zip-compressed'}
_OLE_TYPES = {'application/x-ole-storage', 'application/vnd.ms-office'}
ALLOWED_EXTENSIONS = {
    '.pdf': {'application/pdf', 'application/x-pdf'},
    '.doc': {'application/msword'} | _OLE_TYPES,
    '.docx': {'application/vnd.openxmlformats-officedocument.wordprocessingml.document'} | _ZIP_TYPES,
    '.xls': {'application/vnd.ms-excel'} | _OLE_TYPES,
    '.xlsx': {'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'} | _ZIP_TYPES,
    '.ppt': {'application/vnd.ms-powerpoint'} | _OLE_TYPES,
    '.pptx': {'application/vnd.openxmlformats-officedocument.presentationml.presentation'} | _ZIP_TYPES,
    '.jpg': {'image/jpeg', 'image/pjpeg', 'image/jpg'},   # image/jpg: some Android / old Windows pickers
    '.jpeg': {'image/jpeg', 'image/pjpeg', 'image/jpg'},
    '.png': {'image/png'},
    '.gif': {'image/gif'},
    '.webp': {'image/webp'},
}

GENERIC_CONTENT_TYPES = {'', 'application/octet-stream', 'binary/octet-stream'}

_IMAGE = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
_OFFICE = {'.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx'}

# Which extensions each CompanyResource.resource_type / PropertyMedia.media_type
# may carry. Mirrors the two modals: CompanyResourceUploadModal lets any
# document-like row (document, presentation, spreadsheet) be an Office file,
# a PDF or an image (a fact sheet is often a PNG), and ResourceUploadModal's
# 'document' is a subset of that. Videos are links (external_url), never
# files, so 'video' has no entry and is refused.
_DOCUMENT_LIKE = {'.pdf'} | _OFFICE | _IMAGE
TYPE_EXTENSIONS = {
    'image': _IMAGE,
    'map': {'.jpg', '.jpeg', '.png', '.pdf'},
    'document': _DOCUMENT_LIKE,
    'presentation': _DOCUMENT_LIKE,
    'spreadsheet': _DOCUMENT_LIKE,
}

_OLE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'   # .doc / .xls / .ppt (OLE2 compound file)
_ZIP = b'PK\x03\x04'                          # .docx / .xlsx / .pptx (OOXML is a zip)

# The PDF header may sit anywhere in the first 1,024 bytes (ISO 32000 §7.5.2;
# a BOM or a printer preamble is common in the wild, and the GPU worker reads
# such files), so it is searched for rather than required at byte 0.
_PDF_HEADER_WINDOW = 1024

_MAGIC = {
    '.pdf': (b'%PDF-',),
    '.jpg': (b'\xff\xd8\xff',),
    '.jpeg': (b'\xff\xd8\xff',),
    '.png': (b'\x89PNG\r\n\x1a\n',),
    '.gif': (b'GIF87a', b'GIF89a'),
    '.doc': (_OLE,),
    '.xls': (_OLE,),
    '.ppt': (_OLE,),
    '.docx': (_ZIP,),
    '.xlsx': (_ZIP,),
    '.pptx': (_ZIP,),
}


def _magic_matches(ext: str, head: bytes) -> bool:
    if ext == '.webp':
        return head[:4] == b'RIFF' and head[8:12] == b'WEBP'
    if ext == '.pdf':
        return head.find(b'%PDF-') >= 0
    return any(head.startswith(sig) for sig in _MAGIC[ext])


def extension_of(name: Optional[str]) -> str:
    """The lower-cased extension of an upload's name, '' when it has none."""
    return os.path.splitext(os.path.basename(name or ''))[1].lower()


def problem(upload, kind: str) -> str:
    """Why this upload is refused for a row of type `kind`, or '' when it is
    acceptable. Leaves the file positioned at its start."""
    allowed_for_kind = TYPE_EXTENSIONS.get(kind)
    if allowed_for_kind is None:
        if kind == 'video':
            return 'Videos are added as links, not uploaded files'
        return f'Unknown resource type: {kind}'

    ext = extension_of(getattr(upload, 'name', ''))
    if ext not in ALLOWED_EXTENSIONS:
        return 'File type not allowed. Allowed: PDF, Word, Excel, PowerPoint, JPG, PNG, GIF, WebP'
    if ext not in allowed_for_kind:
        return f'A {kind} cannot be a {ext.lstrip(".").upper()} file'

    content_type = (getattr(upload, 'content_type', '') or '').split(';')[0].strip().lower()
    if content_type not in GENERIC_CONTENT_TYPES and content_type not in ALLOWED_EXTENSIONS[ext]:
        return f'Content type {content_type} does not match a {ext.lstrip(".").upper()} file'

    size = getattr(upload, 'size', 0) or 0
    if size <= 0:
        return 'The file is empty'
    if size > MAX_UPLOAD_BYTES:
        return f'File size must be less than {MAX_UPLOAD_BYTES // (1024 * 1024)}MB'

    head = upload.read(_PDF_HEADER_WINDOW if ext == '.pdf' else 16)
    upload.seek(0)
    if not _magic_matches(ext, head):
        return f'That file is not a {ext.lstrip(".").upper()} file'
    return ''
