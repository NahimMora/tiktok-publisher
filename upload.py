import hashlib
import re

from fastapi import HTTPException
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header
from starlette.requests import ClientDisconnect


MAX_BYTES = 150 * 1024 * 1024


def validate_mp4(path):
    size = path.stat().st_size
    boxes = set()
    with path.open("rb") as file:
        for _ in range(8192):
            position = file.tell()
            if position == size:
                break
            header = file.read(8)
            if len(header) != 8:
                break
            length = int.from_bytes(header[:4], "big")
            kind = header[4:]
            minimum = 8
            if length == 1:
                length = int.from_bytes(file.read(8), "big")
                minimum = 16
            elif length == 0:
                length = size - position
            if position == 0 and (kind != b"ftyp" or length < minimum + 8):
                break
            if length < minimum or position + length > size:
                break
            if length > minimum:
                boxes.add(kind)
            file.seek(position + length)
        if file.tell() == size and {b"ftyp", b"moov", b"mdat"} <= boxes:
            return
    raise HTTPException(422, "El contenido del archivo no tiene una estructura MP4 válida.")


class Upload:
    def __init__(self, output):
        self.output = output
        self.hash = hashlib.sha256()
        self.fields = {}
        self.field = None
        self.filename = None
        self.name = bytearray()
        self.value = bytearray()
        self.disposition = b""
        self.data = bytearray()
        self.uploaded = 0
        self.finished = False

    def on_part_begin(self):
        self.field = None
        self.disposition = b""
        self.data.clear()

    def on_header_field(self, data, start, end):
        self.name.extend(data[start:end])
        if len(self.name) > 100:
            raise HTTPException(400, "Encabezado multipart inválido.")

    def on_header_value(self, data, start, end):
        self.value.extend(data[start:end])
        if len(self.value) > 2048:
            raise HTTPException(400, "Encabezado multipart demasiado largo.")

    def on_header_end(self):
        if self.name.lower() == b"content-disposition":
            self.disposition = bytes(self.value)
        self.name.clear()
        self.value.clear()

    def on_headers_finished(self):
        disposition, options = parse_options_header(self.disposition)
        field = options.get(b"name")
        if disposition != b"form-data" or field not in (b"video", b"caption", b"privacy"):
            raise HTTPException(422, "Los campos permitidos son video, caption y privacy.")
        filename = options.get(b"filename")
        if field == b"video":
            if self.filename or not filename or not filename.lower().endswith(b".mp4"):
                raise HTTPException(422, "Elegí un solo archivo MP4.")
            self.filename = filename.decode("utf-8", errors="replace").replace("\\", "/").rsplit("/", 1)[-1][:255]
        elif filename is not None or field in self.fields:
            raise HTTPException(422, "Campo multipart repetido o inválido.")
        self.field = field

    def on_part_data(self, data, start, end):
        if self.field == b"video":
            self.uploaded += end - start
            if self.uploaded > MAX_BYTES:
                raise HTTPException(413, "El límite es 150 MiB por video.")
            chunk = memoryview(data)[start:end]
            self.output.write(chunk)
            self.hash.update(chunk)
        else:
            if len(self.data) + end - start > 9000:
                raise HTTPException(422, "La descripción supera el límite.")
            self.data.extend(data[start:end])

    def on_part_end(self):
        if self.field != b"video":
            self.fields[self.field] = bytes(self.data)

    def on_end(self):
        self.finished = True


async def stage_file(request, destination):
    length = request.headers.get("content-length", "")
    if not length.isdecimal() or int(length) > MAX_BYTES + 16 * 1024:
        raise HTTPException(413, "La carga requiere Content-Length y admite hasta 150 MiB.")
    idem = request.headers.get("idempotency-key") or None
    if idem and not re.fullmatch(r"[a-zA-Z0-9._-]{1,100}", idem):
        raise HTTPException(400, "Identificador de idempotencia inválido.")
    mime, options = parse_options_header(request.headers.get("content-type", ""))
    boundary = options.get(b"boundary")
    if mime != b"multipart/form-data" or not boundary or len(boundary) > 70:
        raise HTTPException(415, "Enviá un formulario multipart/form-data.")
    try:
        with destination.open("xb") as output:
            upload = Upload(output)
            callbacks = {
                name: getattr(upload, name) for name in (
                    "on_part_begin", "on_header_field", "on_header_value", "on_header_end",
                    "on_headers_finished", "on_part_data", "on_part_end", "on_end",
                )
            }
            parser = MultipartParser(boundary, callbacks)
            total = 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > int(length):
                    raise HTTPException(413, "El cuerpo excede el tamaño declarado.")
                if chunk:
                    parser.write(chunk)
                if total - upload.uploaded > 16 * 1024:
                    raise HTTPException(413, "El formulario contiene demasiados metadatos.")
            parser.finalize()
        if not upload.finished or not upload.filename or total != int(length):
            raise HTTPException(422, "La carga de video está incompleta.")
        caption = upload.fields.get(b"caption", b"").decode("utf-8")
        privacy = upload.fields.get(b"privacy", b"private").decode("ascii")
        if len(caption) > 2200 or privacy not in ("private", "public"):
            raise HTTPException(422, "Descripción o privacidad inválida.")
    except (ClientDisconnect, MultipartParseError, UnicodeError) as error:
        raise HTTPException(422, "Formulario inválido.") from error
    validate_mp4(destination)
    return upload.filename, caption, privacy, upload.hash.hexdigest(), idem
