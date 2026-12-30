"""Round-trip native and fallback XLSX exports without a database or persistent files."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import ctypes as ct
from datetime import date
from decimal import Decimal
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from zipfile import ZipFile

import openpyxl
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def lib(tmp_path_factory):
    # Exercise the same verified shared library as the application when packaged.
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(ROOT))
        import native_core
        packaged = native_core.library()
    if packaged is not None:
        return packaged

    source = ROOT.parent / 'native' / 'go' / 'sheet.go'
    go = shutil.which('go')
    if not source.is_file() or not go or not shutil.which(os.environ.get('CC', 'gcc')):
        pytest.skip('requires the packaged native library or the Go and cgo toolchain')
    tmp = tmp_path_factory.mktemp('native-sheet')
    shutil.copyfile(source, tmp / 'sheet.go')
    (tmp / 'main.go').write_text('package main\nfunc main() {}\n', encoding='utf-8')
    output = tmp / ('sheet.dll' if os.name == 'nt' else 'sheet.so')
    subprocess.run([go, 'build', '-buildmode=c-shared', '-o', str(output), 'sheet.go', 'main.go'],
                   cwd=tmp, env={**os.environ, 'CGO_ENABLED': '1'}, check=True)
    return ct.CDLL(str(output))


@pytest.fixture
def sheet(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    import fast_sheet
    return fast_sheet


def test_types_text_and_precision(lib, sheet):
    special = '  中文 & <仓库> "单双\'" \t\r\n😀 _x0041_ ]]>  '
    row = dict(name=special, zero=0, false=False, left=None, empty='', price=-0.0000000001,
               qty=-123456789012345, code=1234567890123456, long=123456.1234567891,
               exact=Decimal('-123456.1234567891'), tiny=Decimal('1.234567890123456e-16'),
               text='000019', mixed='=1+1', error='#N/A', end=None)
    headers = ['=SUM(A2)', *list(row)[1:]]
    data = sheet.xlsx(lib, [row, dict(reversed(list(row.items())))], headers)
    assert isinstance(data, bytes)
    with ZipFile(BytesIO(data)) as archive:
        assert archive.testzip() is None
        assert b'<f>' not in archive.read('xl/worksheets/sheet1.xml')
    for read_only in (False, True):
        with closing(openpyxl.load_workbook(BytesIO(data), read_only=read_only)) as book:
            assert book.sheetnames == ['数据']
            head, a, b = list(book.active.rows)
            assert [cell.value for cell in head] == headers
            assert head[0].data_type == 's'
            expected = [special, 0, False, None, None, -1e-10, -123456789012345, '1234567890123456',
                        '123456.1234567891', '-123456.1234567891', '0.0000000000000001234567890123456',
                        '000019', '=1+1', '#N/A', None]
            for line in (a, b):
                assert [cell.value for cell in line] == expected
                assert line[1].data_type == 'n' and line[2].data_type == 'b'
                assert all(cell.data_type == 's' for cell in line[7:14])


def test_chunk_boundaries_and_last_column(lib, sheet):
    rows = [{'number': i, 'memo': '💡' * 350 + str(i), 'empty': None} for i in range(4500)]
    data = sheet.xlsx(lib, rows)
    with closing(openpyxl.load_workbook(BytesIO(data), read_only=True)) as book:
        records = book.active.values
        assert next(records) == ('number', 'memo', 'empty')
        for row, saved in zip(rows, records, strict=True):
            assert saved == tuple(row.values())
    wide = dict.fromkeys(range(16384), 0)
    wide[26] = 26
    wide[702] = 702
    wide[16383] = 16383
    with ZipFile(BytesIO(sheet.xlsx(lib, [wide]))) as book:
        xml = book.read('xl/worksheets/sheet1.xml')
        for name, value in [('AA', 26), ('AAA', 702), ('XFD', 16383)]:
            assert f'<c r="{name}2"><v>{value}</v></c>'.encode() in xml


def test_unsupported_input_requests_fallback(lib, sheet):
    for value in (date.today(), b'bytes', object(), float('inf'), float('nan'), Decimal('NaN'),
                  'x\0sY', 'x\x01', '\ud800', '\ufffe', '\uffff', 'a' * 32768, '😀' * 16384):
        assert sheet.xlsx(lib, [{'v': value}]) is None
    assert sheet.xlsx(lib, [{'a': 1}, {'b': 2}]) is None
    assert sheet.xlsx(lib, [{'a': 1}], ['one', 'two']) is None
    assert sheet.xlsx(lib, [dict.fromkeys(range(16385))]) is None
    assert sheet.xlsx(lib, [{'x': 1}] * 1048576) is None
    assert sheet.xlsx(lib, [{'x': 1}], title='a/b') is None
    assert sheet.xlsx(lib, []) is None
    assert sheet.xlsx(None, [{'a': 1}]) is None
    assert sheet.xlsx({}, [{'a': 1}]) is None


def test_native_rejects_truncated_and_untyped_payload(lib, sheet):
    encode, _ = sheet._functions(lib)
    for data in (b'sa', b'n1</v><f>1\0', b'n.\0', b'n1e+\0', b'b123\0', b'sx\0n0\0'):
        address, size = ct.c_void_p(), ct.c_size_t()
        assert not encode(data, len(data), 1, 1, 1, ct.byref(address), ct.byref(size))
        assert not address.value and not size.value


def test_parallel_exports_are_isolated(lib, sheet):
    def work(i):
        value = f'流水 {i}'
        data = sheet.xlsx(lib, [{'t': value}], title=value)
        with closing(openpyxl.load_workbook(BytesIO(data), read_only=True)) as book:
            assert book.active.title == value
            assert list(book.active.values) == [('t',), (value,)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(work, range(16)))


@pytest.mark.parametrize('native', (False, True))
@pytest.mark.parametrize('cols, row, expected', [
    (['b', 'a'], {'a': 42, 'b': 0}, (0, 42)),
    (['=编号', '名称'], {'id': 12345678901234567, 'name': '=1+2'}, ('12345678901234567', '=1+2')),
    (['编号', '含税价'], {'id': '#N/A', 'value': -123456.1234567891}, ('#N/A', '-123456.1234567891')),
    (['编号', '名称'], ('001', '=1'), ('001', '=1')),
])
def test_task_title_order_and_literal_cells(sheet, native, request, cols, row, expected, monkeypatch, tmp_path):
    import tasks
    library = request.getfixturevalue('lib') if native else None
    monkeypatch.setitem(sys.modules, 'native_core', SimpleNamespace(library=lambda: library))
    title = '库存 & "甲"'
    monkeypatch.setattr(tasks, 'EXPORT_DIR', str(tmp_path))
    monkeypatch.setattr(tasks, '_collect', lambda *args: (title, cols, [row]))
    # This fixture has no account database. The jobs suite covers authorization at publication.
    checks = []
    monkeypatch.setattr(tasks, '_export_account', lambda kind, params: checks.append(kind))
    if native and isinstance(row, dict):
        monkeypatch.setattr(tasks, '_save_excel', lambda *args: pytest.fail('unexpected fallback'))
    result = tasks.export_excel('test')
    assert checks == ['test']
    assert result['rows'] == 1 and result['title'] == title
    with closing(openpyxl.load_workbook(result['file'], read_only=True)) as book:
        assert book.active.title == title
        header, saved = tuple(book.active.rows)
        assert [c.value for c in header] == cols
        assert tuple(c.value for c in saved) == expected
        assert all(c.data_type not in {'f', 'e'} for c in (*header, *saved))
