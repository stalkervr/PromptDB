"""File upload endpoint (multipart or raw body). Files land in a temp area and
are moved into the library when the item is created."""

from __future__ import annotations

from ..errors import BadRequest
from ..web.multipart import parse_content_disposition
from ..web.response import Response, json_response


def register(app) -> None:
    app.router.add("POST", "/api/uploads", create)
    app.router.add("GET", "/api/uploads/{upload_id}", read)
    app.router.add("DELETE", "/api/uploads/{upload_id}", cancel)


def create(app, request, params) -> Response:
    max_bytes = app.config.max_upload_bytes
    if request.content_type == "multipart/form-data":
        _fields, files = request.multipart(max_file_bytes=max_bytes, tmp_dir=app.config.uploads_dir)
        if not files:
            raise BadRequest("no file part found; send a multipart field named \"file\"")
        if len(files) > 1:
            raise BadRequest("upload one file per request")
        field = files[0]
        upload = app.uploads.adopt_temp_file(
            field.path, original_name=field.filename, claimed_mime=field.content_type, max_bytes=max_bytes
        )
    else:
        name = request.query("name") or _name_from_raw(request)
        upload = app.uploads.save_stream(
            request.stream, original_name=name, claimed_mime=request.content_type, max_bytes=max_bytes
        )
    return json_response(upload.public(), status=201)


def read(app, request, params) -> Response:
    path = app.uploads.find(params["upload_id"])
    if path is None:
        from ..errors import NotFound

        raise NotFound("upload not found or already used")
    return json_response({"upload_id": params["upload_id"], "size": path.stat().st_size, "name": path.name})


def cancel(app, request, params) -> Response:
    from ..web.response import no_content

    app.uploads.discard(params["upload_id"])
    return no_content()


def _name_from_raw(request) -> str:
    header = request.header("content-disposition") or ""
    _, filename = parse_content_disposition(header)
    return filename or request.query("filename") or "upload"
