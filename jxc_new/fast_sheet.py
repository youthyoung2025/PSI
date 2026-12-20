"""Optional single-sheet XLSX encoder. None asks the caller to use openpyxl."""
import ctypes as ct
from decimal import Decimal
from io import BytesIO
from html import escape
from zipfile import ZIP_DEFLATED, LargeZipFile, ZipFile

from precision_input import excel_number

_MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_PACKAGE = 'http://schemas.openxmlformats.org/package/2006/relationships'
_TYPES = 'application/vnd.openxmlformats-officedocument.spreadsheetml'
_PARTS = {
    '[Content_Types].xml': f'''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="{_TYPES}.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{_TYPES}.worksheet+xml"/>
</Types>''',
    '_rels/.rels': f'''<Relationships xmlns="{_PACKAGE}">
<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/>
</Relationships>''',
    'xl/_rels/workbook.xml.rels': f'''<Relationships xmlns="{_PACKAGE}">
<Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>''',
}

# One UTF-8 batch passed to the DLL at a time. Go accepts at most 4 MiB
# and 16,384 cells. Keep one complete row even for very wide spreadsheets.
_BATCH_CHARS = 1 << 20
_BATCH_CELLS = 8192


def _field(value):
    kind = type(value)
    if value is None:
        return ''
    if kind is str:
        if not value:
            return ''  # openpyxl writes empty strings as blank cells
        # CPython's strict UTF-8 encoder rejects lone surrogates. Excel counts
        # a supplementary character twice towards its UTF-16 cell limit.
        if ('\0' in value or len(value) > 32767 or
                (len(value) > 16383 and len(value.encode('utf-16-le')) > 65534)):
            raise ValueError('invalid spreadsheet text')
        return 's' + value  # always inline text, even for "=...", #N/A and IDs
    if kind is bool:
        return 'b1' if value else 'b0'
    if kind not in (int, float, Decimal):
        raise TypeError('unsupported spreadsheet value')
    text, as_text = excel_number(value)
    if len(text) > 32767:
        raise ValueError('number too long')
    return ('s' if as_text else 'n') + text


def _workbook(title):
    if (not isinstance(title, str) or not title or len(title.encode('utf-16-le')) > 62
            or any(c in title for c in '[]:*?/\\\ufffe\uffff') or any(ord(c) < 32 for c in title)):
        raise ValueError('unsupported sheet name')
    return (f'<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>'
            f'<sheet name="{escape(title)}" sheetId="1" r:id="rId1"/></sheets></workbook>')


def _functions(lib):
    # Indexing creates independent ctypes function objects. Concurrent exports
    # never change the signature of a shared function during an active call.
    encode = lib['psi_sheet_rows']
    encode.argtypes = (ct.c_char_p, ct.c_size_t, ct.c_uint32, ct.c_uint32, ct.c_uint32,
                       ct.POINTER(ct.c_void_p), ct.POINTER(ct.c_size_t))
    encode.restype = ct.c_void_p
    release = lib['psi_sheet_free']
    release.argtypes = (ct.c_void_p,)
    release.restype = None
    return encode, release


def _write_rows(stream, functions, rows, columns, header):
    encode, release = functions
    width = len(columns)

    def flush(first, count, fields):
        fields.append('')
        packet = '\0'.join(fields).encode('utf-8')
        address, size = ct.c_void_p(), ct.c_size_t()
        handle = encode(packet, len(packet), first, count, width, ct.byref(address), ct.byref(size))
        if not handle:
            raise ValueError('unsupported native worksheet data')
        try:
            # ZipFile consumes the borrowed buffer synchronously, without a
            # Python copy of the uncompressed XML or any shared allocator.
            if not address.value or not size.value:
                raise ValueError('empty native worksheet data')
            stream.write((ct.c_ubyte * size.value).from_address(address.value))
        finally:
            release(handle)

    fields = []
    chars = 0
    first = 1
    for index in range(len(rows) + 1):
        values = header if index == 0 else (rows[index - 1][key] for key in columns)
        line = []
        length = 0
        for value in values:
            item = _field(value)
            length += len(item) + 1
            if length > _BATCH_CHARS:
                raise ValueError('row too wide')
            line.append(item)
        if fields and (chars + length > _BATCH_CHARS or len(fields) + width > _BATCH_CELLS):
            flush(first, index + 1 - first, fields)
            fields, chars, first = [], 0, index + 1
        fields.extend(line)
        chars += length
    flush(first, len(rows) + 2 - first, fields)


def xlsx(lib, rows, headers=None, *, title='数据', columns=None):
    """Return XLSX bytes for mapping records, or None without consuming iterators."""
    if lib is None or not isinstance(rows, (list, tuple)) or not 0 < len(rows) < 1048576:
        return None
    try:
        columns = tuple(rows[0].keys()) if columns is None else columns
        header = columns if headers is None else headers
        if not 0 < len(columns) <= 16384 or not isinstance(header, (list, tuple)) or len(header) != len(columns):
            return None
        functions = _functions(lib)
        output = BytesIO()
        with ZipFile(output, 'w', compression=ZIP_DEFLATED, compresslevel=3) as archive:
            for name, data in _PARTS.items():
                archive.writestr(name, data)
            archive.writestr('xl/workbook.xml', _workbook(title))
            with archive.open('xl/worksheets/sheet1.xml', 'w') as stream:
                stream.write(f'<worksheet xmlns="{_MAIN}"><sheetData>'.encode('ascii'))
                _write_rows(stream, functions, rows, columns, header)
                stream.write(b'</sheetData></worksheet>')
        return output.getvalue()
    except (AttributeError, LookupError, TypeError, ValueError, OverflowError, MemoryError,
            OSError, RuntimeError, LargeZipFile, ct.ArgumentError):
        return None
